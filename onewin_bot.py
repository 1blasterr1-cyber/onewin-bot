#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
onewin_bot.py — modified (deposit disabled + bet button)
- Added inline button "Сделать ставку" under recommendations (localized per user language, with 💰 emojis)
- Disabled any deposit checks and deposit messages; after registration confirmation user gets free predictions message
- Keep everything else intact (OCR/ROI, admin, DB, translations, etc.)
"""
import os
import io
import re
import json
import sqlite3
import logging
import threading
import hashlib
import random
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from io import BytesIO
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse

# Optional libs
try:
    import cv2  # noqa
    import numpy as np  # noqa
except Exception:
    cv2 = None  # noqa
    np = None   # noqa

try:
    import pytesseract
    from pytesseract import Output as TESS_OUTPUT
    TESSERACT_AVAILABLE = True
except Exception:
    pytesseract = None
    TESS_OUTPUT = None
    TESSERACT_AVAILABLE = False

from dotenv import load_dotenv
from PIL import Image, ImageFilter, ImageOps, ImageEnhance

from flask import Flask, request, jsonify, redirect
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TimedOut as TgTimedOut
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters

# requests for synchronous Telegram API calls from Flask endpoint
try:
    import requests  # noqa
except Exception:
    requests = None  # noqa

# -------------------- ENV --------------------

# Load env variables
load_dotenv()

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
REFERRAL_LINK = os.getenv("REFERRAL_LINK", "").strip()
POSTBACK_SECRET = os.getenv("POSTBACK_SECRET", "").strip()
FREE_PREDICTIONS = int(os.getenv("FREE_PREDICTIONS", "20"))
TESSERACT_CMD = os.getenv("TESSERACT_CMD", "").strip()
TESSDATA_DIR = os.getenv("TESSDATA_DIR", "").strip()
TESSERACT_LANG = os.getenv("TESSERACT_LANG", "eng+rus")
BASE_URL = os.getenv("BASE_URL", "").strip()
DB_PATH = os.getenv("BOT_DB_PATH", "onewin_bot.db")
FLASK_PORT = int(os.getenv("FLASK_PORT", "5000"))
OWNER_TG_LINK = os.getenv("OWNER_TG_LINK", "https://t.me/your_account")
OWNER_TG_IDS = os.getenv("OWNER_TG_IDS", "").strip()

if OWNER_TG_IDS:
    try:
        OWNER_TG_IDS = [int(x.strip()) for x in OWNER_TG_IDS.split(",") if x.strip()]
    except Exception:
        OWNER_TG_IDS = []
else:
    OWNER_TG_IDS = []

if TESSERACT_CMD and TESSERACT_AVAILABLE:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

# Важно: указываем путь к tessdata, если он задан
if TESSDATA_DIR:
    os.environ["TESSDATA_PREFIX"] = TESSDATA_DIR

# -------------------- LOGGING --------------------
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("onewin_bot")
OCR_WORKERS = int(os.getenv("OCR_WORKERS", "3"))
ocr_pool = ThreadPoolExecutor(max_workers=OCR_WORKERS)
# -------------------- FLASK --------------------
app = Flask(__name__)

# -------------------- TRANSLATIONS --------------------
TRANSLATIONS = {
    "en": {
        "welcome_choice": "Welcome! Choose bot language (default English):",
        "registered_prompt": "💸 To use the bot completely free, click the registration button below. On the website that opens, click 'Visit Site' and register using your preferred method. After registration, return here and press 'Check my registration' — the bot will automatically confirm when the partner sends the postback.",
        "reg_confirmed": "💸 Congratulations — your registration has been confirmed.",
        "deposit_prompt": "💸 Please make a deposit using the button below. Any amount will activate your free predictions. After deposit, press 'Check my deposit' or wait for automatic confirmation.",
        "deposit_confirmed": "✅ You have {n} free predictions available. To ensure the bot generates accurate predictions, please send a clear screenshot showing both team names and their odds only.",
        "subscribe_prompt": "❗To use the bot unlimitedly for a whole month, subscribe via the link below.",
        "subscribe_btn": "✅ Subscribe",
        "register_btn": "📝 Register",
        "check_registration_btn": "🔍 Check my registration",
        "make_deposit_btn": "💰 Make Deposit",
        "check_deposit_btn": "🔎 Check my deposit",
        "analyzing": "🔎 Analyzing screenshot... please wait.",
        "no_ocr": "⚠️ Could not detect odds or teams on the screenshot. Send a clearer screenshot (crop the odds area) or try again.",
        "parse_error": "⚠️ Could not process the image: {err}",
        "must_register": "❌ You must register first.",
        "must_deposit": "❌ You must make a deposit first.",
        "recommendation_prefix": "⚽️ Recommendation:",
        "reason_prefix": "📝 Reason:",
        "reason_template": "After careful analysis of last matches results, position of teams in the tournament, disqualifications and injuries of players, and bookmaker odds/market movement, the edge is on {pick}.",
        "free_used": "🎟️ Free used:",
        "last_no_events": "You have no saved events yet.",
        "last_header": "Your last {n} events:",
        "not_authorized": "❌ You are not authorized to use this command.",
        "grant_usage": "Usage: /grant <tg_id> <n>",
        "grant_random_usage": "Usage: /grant_random <n>",
        "grant_success": "✅ Granted {n} bonus predictions to {tg} (new bonus: {bonus}).",
        "grant_random_success": "✅ Granted {n} bonus predictions to random user {tg} (new bonus: {bonus}).",
        "place_bet_btn": "💰 Place Bet 💰"
    },
    "ru": {
        "welcome_choice": "Добро пожаловать! Выберите язык бота (по умолчанию — английский):",
        "registered_prompt": "💸 Чтобы пользоваться ботом бесплатно, нажмите кнопку регистрации ниже. На открывшейся странице нажмите Visit Site (Перейти на сайт) и завершите регистрацию удобным способом. После регистрации вернитесь сюда и нажмите 'Проверить регистрацию' — бот подтвердит автоматически при получении постбэка.",
        "reg_confirmed": "💸 Поздравляем — ваша регистрация подтверждена.",
        "deposit_prompt": "💸 Поздравляем — ваша регистрация подтверждена. Теперь нужно сделать депозит на сайте через кнопку \"Сделать депозит\" ниже (любая сумма). После подтверждения депозита вы получите бесплатные AI-прогнозы.",
        "free_instructions": "✅ У вас доступно {n} бесплатных прогнозов. Чтобы бот давал точные прогнозы, отправляйте чёткий скрин с названиями обеих команд и их коэффициентами (только это).",
        "subscribe_prompt": "❗Чтобы пользоваться ботом без ограничений в течение месяца, оформите подписку по ссылке ниже.",
        "register_btn": "📝 Регистрация",
        "check_registration_btn": "🔍 Проверить регистрацию",
        "make_deposit_btn": "💰 Сделать депозит",
        "check_deposit_btn": "🔎 Проверить депозит",
        "subscribe_btn": "Оформить подписку / Связаться",
        "analyzing": "🔎 Анализирую скриншот... пожалуйста, подождите.",
        "no_ocr": "⚠️ Не удалось распознать коэффициенты или команды на скриншоте. Отправьте более чёткий скрин (обрежьте область коэффициентов) или попробуйте снова.",
        "parse_error": "⚠️ Не удалось обработать изображение: {err}",
        "must_register": "❌ Сначала вы должны зарегистрироваться.",
        "must_deposit": "❌ Сначала вы должны внести депозит.",
        "recommendation_prefix": "⚽️ Рекомендация:",
        "reason_prefix": "📝 Причина:",
        "reason_template": "После тщательного анализа результатов последних матчей, положения команд в турнире, дисквалификаций и травм игроков, а также коэффициентов букмекеров/движения рынка, преимущество на стороне {pick}.",
        "free_used": "🎟️ Бесплатное использование:",
        "place_bet_btn": "💰 Сделать ставку 💰"
    },
    "zh": {
        "welcome_choice": "欢迎！请选择机器人语言（默认英语）：",
        "registered_prompt": "💸 若要完全免费使用机器人，请点击下面的注册链接。打开的网站上点击“前往网站”，并使用您偏好的方式完成注册。注册完成后返回此处并点击“检查我的注册”——当合作方发送回调时，机器人会自动确认。",
        "reg_confirmed": "💸 恭喜 — 您的注册已确认。",
        "deposit_prompt": "💸 请使用下方按钮进行存款。任何小额存款都将激活您的免费预测。存款后请点击“检查我的存款”或等待自动确认。",
        "free_instructions": "✅ 您有 {n} 次免费预测。为确保准确，请发送清晰截图，仅显示两队名称和赔率。",
        "subscribe_prompt": "❗要无限制使用机器人一个月，请通过下方链接订阅。",
        "register_btn": "📝 注册 (OneWin)",
        "check_registration_btn": "🔍 检查注册",
        "make_deposit_btn": "💰 存款 (OneWin)",
        "check_deposit_btn": "🔎 检查存款",
        "subscribe_btn": "订阅 / 联系",
        "analyzing": "🔎 正在分析截图... 请稍候。",
        "no_ocr": "⚠️ 无法从截图检测到赔率或队伍。发送更清晰的截图（裁剪赔率区域）。",
        "parse_error": "⚠️ 无法处理图像：{err}",
        "must_register": "❌ 您必须先注册。",
        "must_deposit": "❌ 您必须先充值。",
        "place_bet_btn": "💰 下注 💰"
    },
    "ja": {
        "welcome_choice": "ようこそ！ボットの言語を選択してください（英語がデフォルト）：",
        "registered_prompt": "💸 無料で利用するには、下の登録ボタンをクリックしてください。開いたサイトで「サイトへ移動」を押して登録を完了してください。登録後ここに戻り「登録を確認」を押すと、ポストバックで自動確認されます。",
        "reg_confirmed": "💸 登録が確認されました。",
        "deposit_prompt": "💸 下のボタンで入金してください。少額でも無料予測が有効になります。入金後は「入金を確認」を押すか自動確認をお待ちください。",
        "free_instructions": "✅ 無料予測が {n} 回利用可能です。正確な予測のため、両チーム名とオッズのみが写った鮮明なスクリーンショットを送信してください。",
        "subscribe_prompt": "❗1か月間無制限で利用するには、下のリンクから購読してください。",
        "register_btn": "📝 登録 (OneWin)",
        "check_registration_btn": "🔍 登録を確認",
        "make_deposit_btn": "💰 入金 (OneWin)",
        "check_deposit_btn": "🔎 入金を確認",
        "subscribe_btn": "購読 / 連絡",
        "analyzing": "🔎 スクリーンショットを解析しています... お待ちください。",
        "no_ocr": "⚠️ スクリーンショットからオッズやチームを検出できませんでした。より鮮明な画像を送信してください（オッズ部分をトリミング）。",
        "parse_error": "⚠️ 画像を処理できませんでした：{err}",
        "must_register": "❌ まず登録が必要です。",
        "must_deposit": "❌ まず入金が必要です。",
        "place_bet_btn": "💰 ベットする 💰"
    },
    "hi": {
        "welcome_choice": "स्वागत है! बॉट की भाषा चुनें (डिफ़ॉल्ट अंग्रेज़ी):",
        "registered_prompt": "💸 बिना लागत शुरू करने के लिए नीचे रजिस्ट्रेशन बटन पर क्लिक करें। खुले हुए साइट पर 'Go to website' क्लिक कर अपनी पसंदीदा विधि से रजिस्टर करें। रजिस्ट्रेशन के बाद यहाँ वापस आकर 'Check my registration' दबाएँ — पार्टनर के पोस्टबैक पर बॉट स्वचालित पुष्टि करेगा。",
        "reg_confirmed": "💸 बधाई — आपकी पंजीकरण पुष्टि हो गई है。",
        "deposit_prompt": "💸 कृपया नीचे दिए बटन से जमा करें。 कोई भी छोटी राशि आपके मुफ्त पूर्वानुमान को सक्रिय कर देगी。 जमा के बाद 'Check my deposit' दबाएँ या स्वचालित पुष्टिकरण की प्रतीक्षा करें。",
        "free_instructions": "✅ आपके पास {n} मुफ्त पूर्वानुमान उपलब्ध हैं。 सटीक पूर्वानुमान के लिए, केवल दोनों टीमों के नाम और उनके ओड्स दिखाने वाला स्पष्ट स्क्रीनशॉट भेजें。",
        "subscribe_prompt": "❗एक पूरे महीने के लिए अनलिमिटेड उपयोग के लिए, नीचे दिए लिंक से सदस्यता लें。",
        "register_btn": "📝 रजिस्टर करें (OneWin)",
        "check_registration_btn": "🔍 मेरी रजिस्ट्रेशन जांचें",
        "make_deposit_btn": "💰 जमा करें (OneWin)",
        "check_deposit_btn": "🔎 मेरा जमा जांचें",
        "subscribe_btn": "सब्सक्राइब / संपर्क",
        "analyzing": "🔎 स्क्रीनशॉट विश्लेषण कर रहा है... कृपया प्रतीक्षा करें。",
        "no_ocr": "⚠️ स्क्रीनशॉट से ऑड्स या टीम का पता नहीं चल पाया。 स्पष्ट स्क्रीनशॉट भेजें (ऑड्स क्षेत्र काटें)。",
        "parse_error": "⚠️ छवि संसाधित नहीं की जा सकी: {err}",
        "must_register": "❌ पहले आपको पंजीकरण करना होगा。",
        "must_deposit": "❌ पहले आपको जमा करना होगा。",
        "place_bet_btn": "💰 बेट लगाएँ 💰"
    },
    "pt": {
        "welcome_choice": "Bem-vindo! Escolha o idioma do bot (padrão Inglês):",
        "registered_prompt": "💸 Para usar o bot completamente gratuito, clique o botão de registro abaixo. Na página que abrir, clique em 'Go to website' e complete o registro. Depois volte aqui e pressione 'Check my registration' — o bot confirmará automaticamente quando o partner enviar o postback.",
        "reg_confirmed": "💸 Parabéns — seu registro foi confirmado.",
        "deposit_prompt": "💸 Por favor, faça um depósito usando o botão abaixo. Qualquer pequeno valor ativará suas previsões gratuitas. Depois do depósito, pressione 'Check my deposit' ou aguarde a confirmação automática.",
        "free_instructions": "✅ Você tem {n} previsões grátis disponíveis. Para previsões precisas, envie uma captura clara mostrando apenas os nomes das equipes e suas odds.",
        "subscribe_prompt": "❗Para usar o bot sem limites por um mês, assine via o link abaixo.",
        "register_btn": "📝 Registrar (OneWin)",
        "check_registration_btn": "🔍 Verificar registro",
        "make_deposit_btn": "💰 Fazer depósito (OneWin)",
        "check_deposit_btn": "🔎 Verificar depósito",
        "subscribe_btn": "Assinar / Contato",
        "analyzing": "🔎 Analisando captura... por favor aguarde.",
        "no_ocr": "⚠️ Não foi possível detectar odds ou times na captura. Envie uma captura mais clara (recorte a área de odds).",
        "parse_error": "⚠️ Não foi possível processar a imagem: {err}",
        "must_register": "❌ Você precisa se registrar primeiro.",
        "must_deposit": "❌ Você precisa fazer um depósito primeiro.",
        "place_bet_btn": "💰 Fazer aposta 💰"
    },
    "es": {
        "welcome_choice": "¡Bienvenido! Elija el idioma del bot (por defecto Inglés):",
        "registered_prompt": "💸 Para usar el bot completamente gratis, haz clic en el botón de registro abajo. En la página que se abra, haz clic en 'Go to website' y completa el registro. Después de registrarte, vuelve y pulsa 'Check my registration' — el bot confirmará automáticamente cuando el partner envíe el postback.",
        "reg_confirmed": "💸 Felicidades — tu registro ha sido confirmado.",
        "deposit_prompt": "💸 Por favor, realiza un depósito usando el botón abajo. Cualquier pequeña cantidad activará tus pronósticos gratuitas. Tras el depósito, pulsa 'Check my deposit' o espera la confirmación automática.",
        "free_instructions": "✅ Tienes {n} pronósticos gratuitos disponibles. Para asegurar precisión, envía una captura clara que muestre solo los nombres de ambos equipos y sus cuotas.",
        "subscribe_prompt": "❗Para usar el bot ilimitadamente durante un mes, suscríbete mediante el enlace abajo.",
        "register_btn": "📝 Registrarse (OneWin)",
        "check_registration_btn": "🔍 Comprobar registro",
        "make_deposit_btn": "💰 Hacer depósito (OneWin)",
        "check_deposit_btn": "🔎 Comprobar depósito",
        "subscribe_btn": "Suscribirse / Contacto",
        "analyzing": "🔎 Analizando captura... por favor espera.",
        "no_ocr": "⚠️ No se pudieron detectar cuotas o equipos en la captura. Envía una captura más clara (recorta el área de cuotas).",
        "parse_error": "⚠️ No se pudo procesar la imagen: {err}",
        "must_register": "❌ Debes registrarte primero.",
        "must_deposit": "❌ Debes hacer un depósito primero.",
        "place_bet_btn": "💰 Hacer apuesta 💰"
    },
    "ko": {
        "welcome_choice": "환영합니다! 봇 언어를 선택하세요(기본 영어):",
        "registered_prompt": "💸 무료로 사용하려면 아래 등록 버튼을 클릭하세요. 열리는 사이트에서 'Go to website'를 클릭하고 등록을 완료하세요. 등록 후 여기로 돌아와 '등록 확인'을 누르면 partner의 postback으로 자동 확인됩니다.",
        "reg_confirmed": "💸 등록이 확인되었습니다.",
        "deposit_prompt": "💸 아래 버튼으로 입금해 주세요. 소액이라도 무료 예측이 활성화됩니다. 입금 후 '입금 확인'을 누르거나 자동 확인을 기다리세요.",
        "free_instructions": "✅ {n}회의 무료 예측이 있습니다. 정확한 예측을 위해 양 팀 이름과 배당만 보이도록 선명한 스크린샷을 보내주세요.",
        "subscribe_prompt": "❗한 달간 무제한 사용하려면 아래 링크로 구독하세요.",
        "register_btn": "📝 등록 (OneWin)",
        "check_registration_btn": "🔍 등록 확인",
        "make_deposit_btn": "💰 입금 (OneWin)",
        "check_deposit_btn": "🔎 입금 확인",
        "subscribe_btn": "구독 / 문의",
        "analyzing": "🔎 스크린샷을 분석 중입니다... 잠시 기다려 주세요.",
        "no_ocr": "⚠️ 스크린샷에서 배당 또는 팀을 감지할 수 없습니다. 더 선명한 이미지를 보내주세요 (배당 부분을 잘라서).",
        "parse_error": "⚠️ 이미지를 처리할 수 없습니다: {err}",
        "must_register": "❌ 먼저 등록해야 합니다.",
        "must_deposit": "❌ 먼저 입금해야 합니다.",
        "place_bet_btn": "💰 베팅하기 💰"
    },
    "bn": {
        "welcome_choice": "স্বাগতম! বটের ভাষা নির্বাচন করুন (ডিফল্ট ইংরেজি):",
        "registered_prompt": "💸 বিনামূল্যে শুরু করতে নিচের রেজিস্ট্রেশন বোতামে ক্লিক করুন। খোলা পেজে 'Go to website' ক্লিক করে পছন্দমতো রেজিস্ট্রেশন সম্পন্ন করুন। রেজিস্ট্রেশন শেষে এখানে ফিরে এসে 'Check my registration' চাপুন — পার্টনার পোস্টব্যাক এলে বট স্বয়ংক্রিয়ভাবে নিশ্চিত করবে。",
        "reg_confirmed": "💸 রেজিস্ট্রেশন নিশ্চিত হয়েছে。",
        "deposit_prompt": "💸 অনুগ্রহ করে নিচের বোতামে ক্লিক করে ডিপোজিট করুন。 যেকোনো ছোট পরিমাণ আপনার ফ্রি পূর্বাভাস সক্রিয় করবে。",
        "free_instructions": "✅ আপনার কাছে {n}টি ফ্রি পূর্বাভাস আছে। সঠিক পূর্বাভাস পেতে কেবল দুই দল এবং তাদের অডস দেখানো পরিষ্কার স্ক্রিনশট পাঠান。",
        "subscribe_prompt": "❗এক মাসের জন্য আনলিমিটেড ব্যবহারের জন্য নিচের লিঙ্কে সাবস্ক্রাইব করুন。",
        "register_btn": "📝 রেজিস্টার (OneWin)",
        "check_registration_btn": "🔍 রেজিস্ট্রেশন যাচাই",
        "make_deposit_btn": "💰 ডিপোজিট করুন (OneWin)",
        "check_deposit_btn": "🔎 ডিপোজিট যাচাই",
        "subscribe_btn": "সাবস্ক্রাইব / যোগাযোগ",
        "analyzing": "🔎 স্ক্রিনশট বিশ্লেষণ করা হচ্ছে... অপেক্ষা করুন。",
        "no_ocr": "⚠️ স্ক্রিনশট থেকে অনুপাত বা দল শনাক্ত করা যায়নি। আরও পরিষ্কার স্ক্রিনশট পাঠান (অনুপাত অংশ ক্রপ করুন)。",
        "parse_error": "⚠️ ছবি প্রক্রিয়াকরণ সম্ভব না: {err}",
        "must_register": "❌ প্রথমে রেজিস্টার করুন。",
        "must_deposit": "❌ প্রথমে ডিপোজিট করুন。",
        "place_bet_btn": "💰 বাজি ধরুন 💰"
    },
    "it": {
        "welcome_choice": "Benvenuto! Scegli la lingua del bot (predefinita: Inglese):",
        "registered_prompt": "💸 Per usare il bot completamente gratis, clicca il pulsante di registrazione qui sotto. Nella pagina che si apre clicca 'Go to website' e completa la registrazione. Dopo la registrazione torna qui e premi 'Check my registration' — il bot confermerà automaticamente quando il partner invierà il postback.",
        "reg_confirmed": "💸 Congratulazioni — la tua registrazione è stata confermata.",
        "deposit_prompt": "💸 Effettua un deposito usando il pulsante qui sotto. Anche un piccolo importo attiverà le previsioni gratuite.",
        "free_instructions": "✅ Hai {n} previsioni gratuite disponibili. Per accuratezza invia uno screenshot chiaro con solo i nomi delle due squadre e le loro quote.",
        "subscribe_prompt": "❗Per usare il bot illimitatamente per un mese, abbonati tramite il link qui sotto.",
        "register_btn": "📝 Registrati (OneWin)",
        "check_registration_btn": "🔍 Verifica registrazione",
        "make_deposit_btn": "💰 Effettua deposito (OneWin)",
        "check_deposit_btn": "🔎 Verifica deposito",
        "subscribe_btn": "Abbonati / Contatto",
        "analyzing": "🔎 Analizzando lo screenshot... attendere prego.",
        "no_ocr": "⚠️ Impossibile rilevare quote o squadre nello screenshot. Invia uno screenshot più chiaro (ritaglia area quote).",
        "parse_error": "⚠️ Impossibile elaborare l'immagine: {err}",
        "must_register": "❌ Devi prima registrarti.",
        "must_deposit": "❌ Devi prima effettuare un deposito.",
        "place_bet_btn": "💰 Piazzare scommessa 💰"
    },
    "fr": {
        "welcome_choice": "Bienvenue ! Choisissez la langue du bot (par défaut : Anglais) :",
        "registered_prompt": "💸 Pour utiliser le bot gratuitement, cliquez sur le bouton d'inscription ci-dessous. Sur la page ouverte, cliquez sur 'Go to website' et complétez l'inscription. Après l'inscription, revenez et appuyez sur 'Check my registration' — le bot confirmera automatiquement à la réception du postback.",
        "reg_confirmed": "💸 Félicitations — votre inscription a été confirmée.",
        "deposit_prompt": "💸 Veuillez effectuer un dépôt en utilisant le bouton ci-dessous. Tout petit montant activera vos prévisions gratuites.",
        "free_instructions": "✅ Vous avez {n} prévisions gratuites. Pour des prévisions précises, envoyez une capture claire affichant uniquement les noms des deux équipes et leurs cotes.",
        "subscribe_prompt": "❗Pour utiliser le bot illimité pendant un mois, abonnez-vous via le lien ci-dessous.",
        "register_btn": "📝 S'inscrire (OneWin)",
        "check_registration_btn": "🔍 Vérifier l'inscription",
        "make_deposit_btn": "💰 Faire un dépôt (OneWin)",
        "check_deposit_btn": "🔎 Vérifier le dépôt",
        "subscribe_btn": "S'abonner / Contact",
        "analyzing": "🔎 Analyse de la capture... veuillez patienter.",
        "no_ocr": "⚠️ Impossible de détecter les cotes ou les équipes sur la capture. Envoyez une capture plus claire.",
        "parse_error": "⚠️ Impossible de traiter l'image : {err}",
        "must_register": "❌ Vous devez d'abord vous inscrire.",
        "must_deposit": "❌ Vous devez d'abord effectuer un dépôt.",
        "place_bet_btn": "💰 Placer un pari 💰"
    },
    "de": {
        "welcome_choice": "Willkommen! Wählen Sie die Botsprache (Standard Englisch):",
        "registered_prompt": "💸 Um den Bot kostenlos zu nutzen, registrieren Sie sich bitte über den Partnerlink unten. Auf der geöffneten Seite klicken Sie auf 'Go to website' und schließen die Registrierung ab. Nach der Registrierung kehren Sie hierher zurück und drücken 'Check my registration' — der Bot bestätigt automatisch beim Postback des Partners.",
        "reg_confirmed": "💸 Glückwunsch — Ihre Registrierung wurde bestätigt.",
        "deposit_prompt": "💸 Bitte tätigen Sie eine Einzahlung über die Schaltfläche unten. Jeder kleine Betrag aktiviert Ihre kostenlosen Vorhersagen.",
        "free_instructions": "✅ Sie haben {n} kostenlose Vorhersagen. Für genaue Vorhersagen senden Sie bitte einen klaren Screenshot, der nur die beiden Teamnamen und deren Quoten zeigt.",
        "subscribe_prompt": "❗Um den Bot einen Monat lang unbegrenzt zu nutzen, abonnieren Sie über den Link unten.",
        "register_btn": "📝 Registrieren (OneWin)",
        "check_registration_btn": "🔍 Registrierung prüfen",
        "make_deposit_btn": "💰 Einzahlung (OneWin)",
        "check_deposit_btn": "🔎 Einzahlung prüfen",
        "subscribe_btn": "Abonnieren / Kontakt",
        "analyzing": "🔎 Analysiere Screenshot... bitte warten.",
        "no_ocr": "⚠️ Keine Quoten oder Teams erkannt. Senden Sie einen klareren Screenshot.",
        "parse_error": "⚠️ Bild konnte nicht verarbeitet werden: {err}",
        "must_register": "❌ Sie müssen sich zuerst registrieren.",
        "must_deposit": "❌ Sie müssen zuerst einzahlen.",
        "place_bet_btn": "💰 Wette platzieren 💰"
    },
    "tr": {
        "welcome_choice": "Hoş geldiniz! Bot dili seçin (varsayılan İngilizce):",
        "registered_prompt": "💸 Ücretsiz başlamak için aşağıdaki ortak bağlantıdan kaydolun. Açılan sayfada 'Go to website' tıklayın ve kaydı tamamlayın. Kaydın ardından buraya dönüp 'Kayıtımı kontrol et' tuşuna basın — partner postback gönderdiğinde bot otomatik onaylayacaktır.",
        "reg_confirmed": "💸 Tebrikler — kaydınız onaylandı.",
        "deposit_prompt": "💸 Lütfen aşağıdaki buton ile para yatırın. Herhangi küçük bir miktar ücretsiz tahminleri aktive edecektir.",
        "free_instructions": "✅ {n} ücretsiz tahmininiz var. Doğru tahmin için, yalnızca iki takımın isimlerini ve oranlarını gösteren net bir ekran görüntüsü gönderin.",
        "subscribe_prompt": "❗Bir ay boyunca sınırsız kullanmak için aşağıdaki bağlantıdan abone olun.",
        "register_btn": "📝 Kayıt (OneWin)",
        "check_registration_btn": "🔍 Kayıtımı kontrol et",
        "make_deposit_btn": "💰 Para yatır (OneWin)",
        "check_deposit_btn": "🔎 Para yatırmayı kontrol et",
        "subscribe_btn": "Abone Ol / İletişim",
        "analyzing": "🔎 Ekran görüntüsü analiz ediliyor... lütfen bekleyin.",
        "no_ocr": "⚠️ Görüntüден oranlar veya takımlar algılanamadı. Daha net bir görüntü gönderin.",
        "parse_error": "⚠️ Görüntü işlenemedi: {err}",
        "must_register": "❌ Önce kayıt olmalısınız.",
        "must_deposit": "❌ Önce para yatırmalısınız.",
        "place_bet_btn": "💰 Bahis yap 💰"
    },
    "vi": {
        "welcome_choice": "Chào mừng! Chọn ngôn ngữ cho bot (mặc định Tiếng Anh):",
        "registered_prompt": "💸 Để sử dụng bot hoàn toàn miễn phí, nhấp vào nút đăng ký bên dưới. Trên trang mở ra nhấp 'Go to website' và hoàn tất đăng ký bằng phương thức bạn chọn. Sau khi đăng ký, quay lại và nhấn 'Check my registration' — bot sẽ tự động xác nhận khi partner gửi postback.",
        "reg_confirmed": "💸 Chúc mừng — đăng ký của bạn đã được xác nhận.",
        "deposit_prompt": "💸 Vui lòng nạp tiền bằng nút dưới đây. Bất kỳ số tiền nhỏ nào cũng sẽ kích hoạt dự đoán miễn phí.",
        "free_instructions": "✅ Bạn có {n} dự đoán miễn phí. Để dự đoán chính xác, gửi ảnh chụp màn hình rõ ràng chỉ hiển thị tên hai đội và tỷ lệ cược.",
        "subscribe_prompt": "❗Để sử dụng bot không giới hạn trong một tháng, đăng ký qua liên kết bên dưới.",
        "register_btn": "📝 Đăng ký (OneWin)",
        "check_registration_btn": "🔍 Kiểm tra đăng ký",
        "make_deposit_btn": "💰 Nạp tiền (OneWin)",
        "check_deposit_btn": "🔎 Kiểm tra nạp tiền",
        "subscribe_btn": "Đăng ký / Liên hệ",
        "analyzing": "🔎 Đang phân tích ảnh chụp màn hình... vui lòng chờ.",
        "no_ocr": "⚠️ Không thể phát hiện tỷ lệ cược hoặc đội trên ảnh. Gửi ảnh rõ hơn.",
        "parse_error": "⚠️ Không thể xử lý hình ảnh: {err}",
        "must_register": "❌ Bạn phải đăng ký trước.",
        "must_deposit": "❌ Bạn phải nạp tiền trước.",
        "place_bet_btn": "💰 Đặt cược 💰"
    }
}

SUPPORTED_LANGS = [
    ("🇬🇧 English", "en"),
    ("🇷🇺 Русский", "ru"),
    ("🇨🇳 中文", "zh"),
    ("🇯🇵 日本語", "ja"),
    ("🇮🇳 हिन्दी", "hi"),
    ("🇵🇹 Português", "pt"),
    ("🇪🇸 Español", "es"),
    ("🇰🇷 한국어", "ko"),
    ("🇧🇩 বাংলা", "bn"),
    ("🇮🇹 Italiano", "it"),
    ("🇫🇷 Français", "fr"),
    ("🇩🇪 Deutsch", "de"),
    ("🇹🇷 Türkçe", "tr"),
    ("🇻🇳 Tiếng Việt", "vi")
]

def get_text(lang_code, key, **kwargs):
    if not lang_code or lang_code not in TRANSLATIONS:
        lang_code = "en"
    pack = TRANSLATIONS[lang_code]
    # фолбэк: если нет deposit_confirmed — возьмём free_instructions в той же локали
    if key not in pack and key == "deposit_confirmed" and "free_instructions" in pack:
        tmpl = pack["free_instructions"]
    else:
        tmpl = pack.get(key, TRANSLATIONS["en"].get(key, key))
    return tmpl.format(**kwargs) if kwargs else tmpl

# ---------- DB helpers ----------
def ensure_db():
    """
    Создать таблицы users/events при отсутствии и выполнить миграции.
    """
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            tg_id INTEGER PRIMARY KEY,
            username TEXT,
            registered INTEGER DEFAULT 0,
            deposited INTEGER DEFAULT 0,
            free_used INTEGER DEFAULT 0,
            created_at TEXT
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tg_id INTEGER,
            ocr_text TEXT,
            pick TEXT,
            odds TEXT,
            reason TEXT,
            created_at TEXT
        )
    """)
    conn.commit()
    migrate_db(conn)
    conn.commit()
    conn.close()

def migrate_db(conn):
    """
    Убедиться, что нужные колонки существуют в users и events.
    """
    def col_exists(cur, table, col):
        cur.execute(f"PRAGMA table_info({table})")
        cols = [r[1] for r in cur.fetchall()]
        return col in cols

    cur = conn.cursor()
    try:
        if not col_exists(cur, "users", "language"):
            cur.execute("ALTER TABLE users ADD COLUMN language TEXT DEFAULT 'en'")
        if not col_exists(cur, "users", "bonus"):
            cur.execute("ALTER TABLE users ADD COLUMN bonus INTEGER DEFAULT 0")
    except Exception:
        pass

    try:
        if not col_exists(cur, "events", "hash"):
            cur.execute("ALTER TABLE events ADD COLUMN hash TEXT")
        if not col_exists(cur, "events", "ocr_success"):
            cur.execute("ALTER TABLE events ADD COLUMN ocr_success INTEGER DEFAULT 0")
    except Exception:
        pass

def ensure_user(tg_id, username="", language="en"):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    try:
        c.execute("INSERT OR IGNORE INTO users (tg_id, username, language, created_at, bonus) VALUES (?, ?, ?, ?, 0)",
                  (tg_id, username or "", language or "en", datetime.utcnow().isoformat()))
    except sqlite3.OperationalError:
        c.execute("INSERT OR IGNORE INTO users (tg_id, username, language, created_at) VALUES (?, ?, ?, ?)",
                  (tg_id, username or "", language or "en", datetime.utcnow().isoformat()))
    if username:
        c.execute("UPDATE users SET username=? WHERE tg_id=?", (username, tg_id))
    conn.commit()
    conn.close()

def set_registered(tg_id, val=True):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO users (tg_id, created_at) VALUES (?, ?)", (tg_id, datetime.utcnow().isoformat()))
    c.execute("UPDATE users SET registered=? WHERE tg_id=?", (1 if val else 0, tg_id))
    conn.commit(); conn.close()

def set_deposited(tg_id, val=True):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO users (tg_id, created_at) VALUES (?, ?)", (tg_id, datetime.utcnow().isoformat()))
    c.execute("UPDATE users SET deposited=? WHERE tg_id=?", (1 if val else 0, tg_id))
    conn.commit(); conn.close()

def set_language(tg_id, lang_code):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO users (tg_id, created_at) VALUES (?, ?)", (tg_id, datetime.utcnow().isoformat()))
    c.execute("UPDATE users SET language=? WHERE tg_id=?", (lang_code, tg_id))
    conn.commit(); conn.close()

def get_user(tg_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    try:
        c.execute("SELECT tg_id, username, registered, deposited, free_used, language, bonus FROM users WHERE tg_id=?", (tg_id,))
        r = c.fetchone()
    except Exception:
        c.execute("SELECT tg_id, username, registered, deposited, free_used, language FROM users WHERE tg_id=?", (tg_id,))
        r = c.fetchone()
        conn.close()
        if not r:
            return None
        return {"tg_id": r[0], "username": r[1], "registered": bool(r[2]), "deposited": bool(r[3]), "free_used": r[4] or 0, "language": r[5] or "en", "bonus": 0}
    conn.close()
    if not r:
        return None
    return {"tg_id": r[0], "username": r[1], "registered": bool(r[2]), "deposited": bool(r[3]), "free_used": r[4] or 0, "language": r[5] or "en", "bonus": r[6] or 0}

def inc_free_used(tg_id):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("INSERT OR IGNORE INTO users (tg_id, created_at) VALUES (?, ?)", (tg_id, datetime.utcnow().isoformat()))
    c.execute("UPDATE users SET free_used = free_used + 1 WHERE tg_id=?", (tg_id,))
    conn.commit()
    c.execute("SELECT free_used FROM users WHERE tg_id=?", (tg_id,))
    r = c.fetchone()
    conn.close()
    return r[0] if r else 0

def grant_bonus(tg_id, n):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    try:
        c.execute("INSERT OR IGNORE INTO users (tg_id, created_at, bonus) VALUES (?, ?, 0)", (tg_id, datetime.utcnow().isoformat()))
    except sqlite3.OperationalError:
        c.execute("INSERT OR IGNORE INTO users (tg_id, created_at) VALUES (?, ?)", (tg_id, datetime.utcnow().isoformat()))
        conn.commit()
        try:
            cur2 = conn.cursor()
            cur2.execute("ALTER TABLE users ADD COLUMN bonus INTEGER DEFAULT 0")
            conn.commit()
        except Exception:
            pass
    c.execute("UPDATE users SET bonus = COALESCE(bonus,0) + ? WHERE tg_id=?", (int(n), tg_id))
    conn.commit()
    c.execute("SELECT bonus FROM users WHERE tg_id=?", (tg_id,))
    r = c.fetchone()
    conn.close()
    return r[0] if r else 0

def grant_random_bonus(n):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT tg_id FROM users WHERE registered=1 ORDER BY RANDOM() LIMIT 1")
    r = c.fetchone()
    if not r:
        conn.close()
        return None, None
    tg_id = r[0]
    c.execute("UPDATE users SET bonus = COALESCE(bonus,0) + ? WHERE tg_id=?", (int(n), tg_id))
    conn.commit()
    c.execute("SELECT bonus FROM users WHERE tg_id=?", (tg_id,))
    new = c.fetchone()
    conn.close()
    return tg_id, (new[0] if new else None)

def get_users_stats():
    """
    Возвращает словарь с разными цифрами по юзерам.
    """
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    # всего юзеров
    c.execute("SELECT COUNT(*) FROM users")
    total = c.fetchone()[0] or 0

    # сколько нажали регистрацию
    c.execute("SELECT COUNT(*) FROM users WHERE registered=1")
    registered = c.fetchone()[0] or 0

    # сколько внесли депозит (мы больше не используем депозит, значение, скорее всего, будет 0)
    c.execute("SELECT COUNT(*) FROM users WHERE deposited=1")
    deposited = c.fetchone()[0] or 0

    conn.close()
    return {
        "total": total,
        "registered": registered,
        "deposited": deposited,
    }

# BEGIN PATCH B (save_event)
def save_event(tg_id, ocr_text, pick, odds, reason, ocr_success):
    data = f"{tg_id}|{ocr_text or ''}|{pick or ''}|{odds or ''}|{reason or ''}|{datetime.utcnow().isoformat()}"
    h = hashlib.sha256(data.encode("utf-8")).hexdigest()
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    cur.execute("PRAGMA table_info(events)")
    cols = [r[1] for r in cur.fetchall()]
    if not cols:
        cur.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER, ocr_text TEXT, pick TEXT, odds TEXT, reason TEXT, created_at TEXT, hash TEXT, ocr_success INTEGER DEFAULT 0)")
        conn.commit()
        cols = ["tg_id","ocr_text","pick","odds","reason","created_at","hash","ocr_success"]
    else:
        for col, ddl in [
            ("hash", "ALTER TABLE events ADD COLUMN hash TEXT"),
            ("ocr_success", "ALTER TABLE events ADD COLUMN ocr_success INTEGER DEFAULT 0"),
        ]:
            if col not in cols:
                try:
                    cur.execute(ddl); conn.commit()
                except Exception:
                    pass

    cur.execute("PRAGMA table_info(events)")
    existing = [r[1] for r in cur.fetchall()]
    mapping = {
        "tg_id": tg_id,
        "ocr_text": (ocr_text or ""),
        "pick": (pick or ""),
        "odds": (str(odds) if odds is not None else ""),
        "reason": (reason or ""),
        "created_at": datetime.utcnow().isoformat(),
        "hash": h,
        "ocr_success": 1 if ocr_success else 0,
    }
    cols_to_use, vals, qs = [], [], []
    for c, v in mapping.items():
        if c in existing:
            cols_to_use.append(c); vals.append(v); qs.append("?")

    try:
        sql = f"INSERT INTO events ({', '.join(cols_to_use)}) VALUES ({', '.join(qs)})"
        cur.execute(sql, tuple(vals)); conn.commit()
    except Exception:
        try:
            cur.execute("DROP TABLE IF EXISTS events")
            cur.execute("CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, tg_id INTEGER, ocr_text TEXT, pick TEXT, odds TEXT, reason TEXT, created_at TEXT, hash TEXT, ocr_success INTEGER DEFAULT 0)")
            conn.commit()
            cur.execute("INSERT INTO events (tg_id, ocr_text, pick, odds, reason, created_at, hash, ocr_success) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (tg_id, (ocr_text or ""), (pick or ""), (str(odds) if odds is not None else ""), (reason or ""),
                         datetime.utcnow().isoformat(), h, 1 if ocr_success else 0))
            conn.commit()
        except Exception:
            logger.exception("Fatal: failed to insert event even after recreating table")
    finally:
        conn.close()
    return h
# END PATCH B

def get_last_events(tg_id, limit=5):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT created_at, pick, odds, reason, hash FROM events WHERE tg_id=? ORDER BY id DESC LIMIT ?", (tg_id, limit))
    rows = c.fetchall()
    conn.close()
    return rows

# ---------- OCR helpers ----------
TEAM_RE = re.compile(
    r'([A-Za-z0-9ёЁа-яА-Я\u4e00-\u9fff\-\.\'\" ]+)\s+'
    r'(?:vs|v|vs\.|:|-|—|–)'
    r'\s+([A-Za-z0-9ёЁа-яА-Я\u4e00-\u9fff\-\.\'\" ]+)',
    re.IGNORECASE
)

KW_1X2_HEADERS = (
    "результат", "результат матча",
    "match result", "result",
    "основная игра", "1x2", "1х2"
)

# Fuzzy regex для "Результат" и "матча" (латиница/кириллица микс)
RE_REZULTAT_LIKE = re.compile(r'[pр][eе][zз3s][yу][lлiI1n][bь6][tт][aа][tт]', re.IGNORECASE)
RE_MATCHA_LIKE   = re.compile(r'[mм][aа][tт][cс]?h?[ч][aа]', re.IGNORECASE)

def normalize_number_token(s):
    if not s:
        return None
    s = str(s)
    s = (s.replace('\u00A0','').replace('\u202F','')
           .replace('O','0').replace('o','0')
           .replace('l','1').replace('I','1')
           .replace('S','5').replace('s','5')
           .replace('B','8'))
    s = s.replace('，',',').replace('。','.')
    s = re.sub(r"[^0-9\.,]", "", s)
    s = s.replace(',', '.')
    if s.count('.') > 1:
        parts = s.split('.')
        s = ''.join(parts[:-1]) + '.' + parts[-1]
    s = s.strip('.')
    if s == "":
        return None
    try:
        v = float(s)
    except Exception:
        return None
    if v >= 100 and v <= 999 and '.' not in s:
        v2 = v / 100.0
        if 1.01 <= v2 <= 100.0:
            return v2
    if 1.01 <= v <= 1000:
        return v
    return None

def preprocess_image_for_ocr(img_obj, variant=0):
    img = img_obj.convert("RGB")
    w, h = img.size
    if w < 1600:
        img = img.resize((int(w * 3), int(h * 3)), Image.BICUBIC)
    gray = img.convert("L")
    if variant == 0:
        out = ImageOps.autocontrast(gray)
        out = out.filter(ImageFilter.MedianFilter(size=3))
        out = ImageEnhance.Sharpness(out).enhance(2.0)
    elif variant == 1:
        out = ImageOps.autocontrast(gray)
        out = out.filter(ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3))
        out = ImageEnhance.Sharpness(out).enhance(1.5)
    elif variant == 2:
        inv = ImageOps.invert(gray)
        out = ImageOps.autocontrast(inv)
        out = out.filter(ImageFilter.MedianFilter(size=3))
        out = ImageEnhance.Sharpness(out).enhance(1.8)
    else:
        out = gray
    return out

def ocr_image_to_data_from_pil(pil_img, lang=None, psm=6, config_extra=""):
    if not TESSERACT_AVAILABLE:
        return []
    cfg = f"--oem 3 --psm {psm} {config_extra}".strip()
    try:
        data = pytesseract.image_to_data(
            pil_img,
            lang=(lang or TESSERACT_LANG),
            config=cfg,
            output_type=pytesseract.Output.DICT
        )
    except Exception:
        try:
            data = pytesseract.image_to_data(
                pil_img,
                output_type=pytesseract.Output.DICT
            )
        except Exception:
            return []

    tokens = []
    n = len(data.get("text", []))
    for i in range(n):
        txt = (data["text"][i] or "").strip()
        if not txt:
            continue
        conf_raw = (data.get("conf", []) or [None])[i]
        try:
            conf = int(float(conf_raw)) if conf_raw not in (None, "", "-1") else -1
        except Exception:
            conf = -1

        tokens.append({
            "text": txt,
            "left": int((data.get("left", [0]) or [0])[i]),
            "top": int((data.get("top", [0]) or [0])[i]),
            "width": int((data.get("width", [0]) or [0])[i]),
            "height": int((data.get("height", [0]) or [0])[i]),
            "conf": conf,
        })
    return tokens

def ocr_image_to_data(img_bytes, lang=None, psm=6, config_extra=""):
    try:
        pil = Image.open(BytesIO(img_bytes)).convert("RGB")
    except Exception:
        return []
    return ocr_image_to_data_from_pil(
        pil, lang=lang, psm=psm, config_extra=config_extra
    )

# TEXT OCR for anchors
def ocr_image_to_data_text(img_bytes):
    if not TESSERACT_AVAILABLE:
        return []
    try:
        base = Image.open(BytesIO(img_bytes)).convert("RGB")
    except Exception:
        return []

    best_tokens, best_score = [], -1
    variants = [0, 1]  # см. preprocess_image_for_ocr
    # приоритетно рус+англ; если в .env пусто, подстрахуемся значением по умолчанию
    lang = (TESSERACT_LANG or "rus+eng")

    DRAW_KEYS = ("нич", "ничья", "draw", "x", "х", "result", "результат", "match", "матч")

    for var in variants:
        proc = preprocess_image_for_ocr(base, variant=var)

        tmp = []
        for _psm in (6, 11):
            toks = ocr_image_to_data_from_pil(
                proc, lang=lang, psm=_psm, config_extra="-c preserve_interword_spaces=1"
            )
            for t in toks:
                txt = (t.get('text') or '').strip()
                if not txt:
                    continue
                conf = t.get('conf', -1) or -1
                lo = txt.lower()

                if normalize_number_token(txt) is not None:
                    tmp.append(t); continue
                if any(k in lo for k in DRAW_KEYS):
                    tmp.append(t); continue
                if conf >= 25:
                    tmp.append(t)

        score = len(tmp) + sum(((t.get('conf') or 0)/100.0) for t in tmp)
        if score > best_score:
            best_score, best_tokens = score, tmp

    return best_tokens

# DIGIT OCR for odds (multi variants + psm)
def ocr_image_to_data_digits_multi(img_bytes):
    if not TESSERACT_AVAILABLE:
        return []

    try:
        base = Image.open(BytesIO(img_bytes)).convert("RGB")
    except Exception:
        return []

    best, best_score = [], -1
    for var in (0, 1, 2):
        pil = preprocess_image_for_ocr(base, variant=var)
        for psm in (6, 7, 11, 12, 13):
            try:
                data = pytesseract.image_to_data(
                    pil,
                    lang="eng",
                    config=f"--oem 3 --psm {psm} -c tessedit_char_whitelist=0123456789.,",
                    output_type=pytesseract.Output.DICT,
                )
            except Exception:
                continue

            toks = []
            n = len(data.get("text", []))
            for i in range(n):
                txt = (data["text"][i] or "").strip()
                if not txt:
                    continue
                v = normalize_number_token(txt)
                if v is None:
                    continue
                toks.append({
                    "text": txt,
                    "left": int((data.get("left", [0]) or [0])[i]),
                    "top": int((data.get("top", [0]) or [0])[i]),
                    "width": int((data.get("width", [0]) or [0])[i]),
                    "height": int((data.get("height", [0]) or [0])[i]),
                    "conf":  int(float((data.get("conf", []) or ["-1"])[i] or "-1")),
                    "val": float(v),
                })

            score = len(toks)
            if score > best_score:
                best_score, best = score, toks

    return best

# helpers for rows
def _is_probable_odd(v: float) -> bool:
    return 1.01 <= v <= 15.0

def _group_by_rows(numeric_tokens, band_px=28):
    rows = {}
    for n in numeric_tokens:
        key = int(n['top'] / band_px)
        rows.setdefault(key, []).append(n)
    for k in rows:
        rows[k] = sorted(rows[k], key=lambda x: x['left'])
    return rows

# ----- ROI crop -----
MARKET_HEADER_KEYS = {"результат", "результат матча", "match result", "result", "1x2", "1х2",
                      "основной исход", "победа в матче", "match odds", "full time result", "win/draw/win"}
MARKET_STOP_KEYS = {
    "двойн", "double", "шанс",
    "обе", "оба", "btts",
    "тотал", "total", "over", "under",
    "фора", "гандикап", "handicap",
    "тайм", "период", "сет", "period", "half",
    "точн", "счет", "счёт", "score",
    "углов", "corners", "голы", "goals"
}

def _low(s):
    return (s or "").strip().lower()

def detect_1x2_bounds(tokens, H):
    if not tokens:
        return (None, None)

    def _is_header(txt: str) -> bool:
        t = _low(txt)
        if any(k in t for k in ("1x2", "1х2", "результат", "result")):
            return True
        return bool(RE_REZULTAT_LIKE.search(txt))

    def _is_match_word(txt: str) -> bool:
        t = _low(txt)
        if any(k in t for k in ("матч", "матча", "match")):
            return True
        return bool(RE_MATCHA_LIKE.search(txt))

    y_header = None
    for t in sorted(tokens, key=lambda z: int(z.get("top", 0))):
        txt = (t.get("text") or "").strip()
        if not txt:
            continue
        if _is_header(txt):
            y_candidate = int(t.get("top", 0))
            near = [
                tt for tt in tokens
                if abs(int(tt.get("top", 0)) - y_candidate) <= 80 and _is_match_word(tt.get("text") or "")
            ]
            y_header = min([y_candidate] + [int(tt.get("top", 0)) for tt in near]) if near else y_candidate
            break

    if y_header is None:
        return (None, None)

    y0 = max(0, y_header + 40)

    y_next = None
    for t in sorted(tokens, key=lambda z: int(z.get("top", 0))):
        top = int(t.get("top", 0))
        if top <= y0 + 60:
            continue
        txt = _low(t.get("text"))
        if any(k in txt for k in MARKET_STOP_KEYS):
            y_next = top
            break

    y1 = (y_next - 8) if y_next else min(H, y0 + 520)
    if y1 <= y0 + 20:
        return (None, None)
    return (y0, y1)

_DC_PAT = re.compile(r'(?:\b1\s*[xх]\b|\b[xх]\s*2\b|\b1\s*2\b|двойн|double|शанс|или)', re.IGNORECASE)

def row_has_dc_context(tokens, row_top, x_left, x_right, y_pad=80, x_pad=60):
    for t in tokens:
        txt = (t.get("text") or "").strip()
        if not txt:
            continue
        if normalize_number_token(txt) is not None:
            continue
        top = int(t.get("top", 0))
        left = int(t.get("left", 0))
        if (row_top - y_pad) <= top <= (row_top + y_pad) and (x_left - x_pad) <= left <= (x_right + x_pad):
            if _DC_PAT.search(txt):
                return True
    return False

DRAW_KEYS = {"нич", "ничья", "draw", "x", "х"}
NON1X2_PAT = re.compile(
    r'(тотал|over|under|фора|гандикап|handicap|оба|обе|btts|углов|corners|гол|точн|счет|счёт|score)',
    re.IGNORECASE
)

def row_has_draw_label(tokens, row_top, x_left, x_right, y_pad=140, x_pad=140):
    cx = (x_left + x_right) // 2
    for t in tokens:
        txt = (t.get("text") or "").strip().lower()
        if not txt or normalize_number_token(txt) is not None:
            continue
        top = int(t.get("top", 0)); left = int(t.get("left", 0))
        if (row_top - y_pad) <= top <= (row_top + y_pad) and (x_left - x_pad) <= left <= (x_right + x_pad):
            if any(k in txt for k in {"нич", "ничья", "draw", "x", "х"}):
                mid = left + int(t.get("width", 0)) // 2
                if abs(mid - cx) <= int((x_right - x_left) * 0.45):
                    return True
    return False

def row_has_non1x2_context(tokens, row_top, x_left, x_right, y_pad=100, x_pad=80):
    for t in tokens:
        txt = (t.get("text") or "").strip()
        if not txt or normalize_number_token(txt) is not None:
            continue
        top = int(t.get("top", 0)); left = int(t.get("left", 0))
        if (row_top - y_pad) <= top <= (row_top + y_pad) and (x_left - x_pad) <= left <= (x_right + x_pad):
            if NON1X2_PAT.search(txt):
                return True
    return False

def crop_match_result_area(img_bytes: bytes):
    try:
        pil = Image.open(BytesIO(img_bytes)).convert("RGB")
        W, H = pil.size
    except Exception:
        return None

    # ключевой патч: если текстовый OCR пустой — пробуем общий image_to_data
    tokens_txt = ocr_image_to_data_text(img_bytes) or ocr_image_to_data(img_bytes) or []
    if not tokens_txt:
        return None

    y0, y1 = detect_1x2_bounds(tokens_txt, H)
    if y0 is not None and y1 is not None and (y1 - y0) >= 40:
        n_inside = 0
        for t in tokens_txt:
            v = normalize_number_token(t.get("text"))
            if v is None or not (1.01 <= v <= 20.0):
                continue
            top = int(t.get("top", 0))
            if y0 <= top <= y1:
                n_inside += 1
        if n_inside >= 3:
            buf = BytesIO()
            pil.crop((int(W*0.04), y0, int(W*0.96), y1)).save(buf, "PNG")
            return buf.getvalue()

    # fallback через якорь "ничья/draw/x"
    draw_labels = []
    for t in tokens_txt:
        s = (t.get("text") or "").strip().lower()
        if not s:
            continue
        if s in {"ничья","draw","x","х"} or "нич" in s:
            draw_labels.append({
                "left": int(t.get("left",0)),
                "top": int(t.get("top",0)),
                "width": int(t.get("width",0)),
                "height": int(t.get("height",0)),
            })
    if not draw_labels:
        return None

    # ЧИСЛА БЕРЁМ ИЗ digits-OCR (склеенные 2.70 / 3.40 / 2.60)
    num_tokens = ocr_image_to_data_digits_multi(img_bytes) or []
    nums = []
    for t in num_tokens:
        v = float(t.get("val")) if "val" in t else normalize_number_token(t.get("text"))
        if v is None or not (1.01 <= v <= 20.0):
            continue
        nums.append({
            "val": float(v),
            "left": int(t.get("left", 0)),
            "top": int(t.get("top", 0)),
            "width": int(t.get("width", 0)),
            "height": int(t.get("height", 0)),
        })
    if not nums:
        return None

    best = None
    for d in draw_labels:
        d_cx = d["left"] + d["width"] // 2
        row_top = d["top"]
        row_nums = [n for n in nums if abs(n["top"] - row_top) <= 90]
        if len(row_nums) < 3:
            continue
        mid = min(row_nums, key=lambda n: abs((n["left"] + n["width"]//2) - d_cx))
        lefts  = [n for n in row_nums if n["left"] < mid["left"]]
        rights = [n for n in row_nums if n["left"] > mid["left"]]
        if not lefts or not rights:
            continue
        L = max(lefts, key=lambda x: x["left"])
        R = min(rights, key=lambda x: x["left"])
        spread = R["left"] - L["left"]
        if spread < 80:
            continue
        d1, d2 = mid["left"] - L["left"], R["left"] - mid["left"]
        ratio = (min(d1, d2)+1) / (max(d1, d2)+1)
        score = spread * ratio
        if (best is None) or (score > best[0]):
            best = (score, L, mid, R)

    if not best:
        return None

    _, L, M, R = best
    row_y = min(L["top"], M["top"], R["top"])
    x0 = max(0, L["left"] - int(W * 0.10))
    x1 = min(W, R["left"] + int(W * 0.18))
    y0 = max(0, row_y - 130)
    y1 = min(H, row_y + 180)
    buf = BytesIO()
    pil.crop((x0, y0, x1, y1)).save(buf, "PNG")
    return buf.getvalue()

def _pick_triple_from_raw(raw_text: str):
    nums = re.findall(r'\d+(?:[.,]\d+)?', raw_text or "")
    vals = []
    for n in nums:
        v = normalize_number_token(n)
        if v is not None and 1.01 <= v <= 20.0:
            vals.append(v)
    if len(vals) >= 3:
        return (round(vals[0], 2), round(vals[1], 2), round(vals[2], 2))
    return None

# === Parsing 1X2 ===
def parse_teams_and_odds_from_image(img_bytes, strict=True):
    tokens_text = ocr_image_to_data_text(img_bytes) or []
    tokens_num  = ocr_image_to_data_digits_multi(img_bytes) or []

    # размеры картинки (для ROI-границ)
    try:
        pil = Image.open(BytesIO(img_bytes)).convert("RGB")
        W, H = pil.size
    except Exception:
        W, H = 0, 0

    # сырой текст ради отладки/логов
    raw_text = " ".join(
        [t.get('text','') for t in sorted(tokens_text, key=lambda x: (int(x.get('top',0)), int(x.get('left',0))))
         if re.search(r"[A-Za-zА-Яа-я\u4e00-\u9fff]", t.get('text',''))]
    )

    # вертикальные границы секции «Результат матча»
    y0, y1 = detect_1x2_bounds(tokens_text, H)
    if strict and (y0 is None or y1 is None):
        return {"raw": raw_text, "teams": None, "odds": [], "ones": None}
    if y0 is None or y1 is None:
        y0, y1 = 0, H

    # собрать числа в границах
    nums = []
    for t in tokens_num:
        top = int(t.get("top", 0))
        if not (y0 <= top <= y1):
            continue
        txt = (t.get("text") or "").strip()
        v = normalize_number_token(txt)
        if v is None or not (1.01 <= v <= 20.0):
            continue
        nums.append({
            "val": float(v),
            "left": int(t.get("left", 0)),
            "top": top,
            "width": int(t.get("width", 0)),
            "height": int(t.get("height", 0)),
        })
    nums.sort(key=lambda x: (x["top"], x["left"]))

    # сгруппировать по «рядам»
    band = 36  # было 30 — сделали чуть шире
    rows = {}
    for n in nums:
        key = int(n["top"] / band)
        rows.setdefault(key, []).append(n)
    for k in rows:
        rows[k] = sorted(rows[k], key=lambda x: x["left"])

    def score_row(items):
        if len(items) < 3:
            return -1.0, None
        best = None
        for i in range(len(items)-2):
            L, M, R = items[i], items[i+1], items[i+2]
            spread = R["left"] - L["left"]
            if spread < 80:
                continue
            d1, d2 = M["left"] - L["left"], R["left"] - M["left"]
            ratio = (min(d1, d2) + 1) / (max(d1, d2) + 1)
            between = 160.0 if min(L["val"], R["val"]) <= M["val"] <= max(L["val"], R["val"]) else 0.0
            shape = 40.0 if max(L["val"], M["val"], R["val"]) <= 15.0 else 0.0
            s = spread * ratio + between + shape
            if (best is None) or (s > best[0]):
                best = (s, (L, M, R))
        return best or (-1.0, None)

    # 1) «умный» путь с контекстом
    best_row, best_score = None, -1.0
    need_draw_label = not strict  # если пришёл ROI (strict=True) — НЕ требуем видимого «Ничья»

    for k, items in rows.items():
        s, triple = score_row(items)
        if not triple:
            continue
        L, M, R = triple
        row_top = min(L["top"], M["top"], R["top"])
        if row_has_dc_context(tokens_text, row_top, L["left"], R["left"]):
            continue
        if row_has_non1x2_context(tokens_text, row_top, L["left"], R["left"]):
            continue
        if need_draw_label and not row_has_draw_label(tokens_text, row_top, L["left"], R["left"]):
            continue
        if s > best_score:
            best_score, best_row = s, triple

    # 2) Чисто-цифровой фолбэк (более терпимый)
    if not best_row:
        fb_row, fb_score = None, -1.0
        for k, items in rows.items():
            for i in range(len(items)-2):
                L, M, R = items[i], items[i+1], items[i+2]
                spread = R["left"] - L["left"]
                if spread < 70:
                    continue
                d1, d2 = M["left"] - L["left"], R["left"] - M["left"]
                ratio = (min(d1, d2) + 1) / (max(d1, d2) + 1)
                vals = (L["val"], M["val"], R["val"])
                if not (1.01 <= min(vals) <= max(vals) <= 20.0):
                    continue
                # отсечь тоталы/микро-коэфы
                if any(v < 1.05 for v in vals):
                    continue
                s = spread * ratio
                if s > fb_score:
                    fb_score, fb_row = s, (L, M, R)
        if fb_row:
            best_row = fb_row

    teams = None
    ones = None

    if best_row:
        L, M, R = best_row
        ones = (round(L["val"], 2), round(M["val"], 2), round(R["val"], 2))

        # --- имена команд (жёсткое окно и чистка мусора) ---
        NOISE = {
            "готово","telegram","меню","главная","казино","free","money","спорт",
            "тотал","двойной","шанс","результат","матча","футбол","лига","чемпионов",
            "iwdftj.com","1wfdtj.com","1Iwfdtj.com","iwfdtj.com"
        }
        def clean_name(name: str|None) -> str|None:
            if not name:
                return None
            s = re.sub(r"[^A-Za-zА-Яа-я\u4e00-\u9fff '\-]", " ", name)
            s = re.sub(r"\s+", " ", s).strip()
            if not s:
                return None
            low = s.lower()
            if any(w in low for w in NOISE):
                return None
            letters = len(re.findall(r"[A-Za-zА-Яа-я\u4e00-\u9fff]", s))
            nonlet  = len(s) - letters
            if letters < 2 or nonlet > letters or len(s) > 32:
                return None
            return s

        left_parts, right_parts = [], []
        row_top = min(L["top"], M["top"], R["top"])
        for t in tokens_text:
            txt = (t.get("text") or "").strip()
            if not txt or normalize_number_token(txt) is not None:
                continue
            t_left = int(t.get("left", 0)); t_top = int(t.get("top", 0))

            # только рядом со строкой 1×2
            if not (row_top - 35 <= t_top <= row_top + 120):
                continue

            if t_left < L["left"] and (L["left"] - t_left) <= 450:
                left_parts.append((t_top, t_left, txt))
            elif t_left > R["left"] and (t_left - R["left"]) <= 450:
                right_parts.append((t_top, t_left, txt))

        name_l = " ".join(p[2] for p in sorted(left_parts)[:4]).strip() if left_parts else None
        name_r = " ".join(p[2] for p in sorted(right_parts)[:4]).strip() if right_parts else None
        name_l = clean_name(name_l)
        name_r = clean_name(name_r)
        if name_l and name_r:
            teams = (name_l, name_r)

    return {"raw": raw_text, "teams": teams, "odds": [n["val"] for n in nums], "ones": ones}

# === Local analysis (favorite) ===
def generate_local_analysis(parsed):
    reason = ("Based on 1X2 market pricing: selecting the favorite side "
              "(lowest price between P1 and P2).")
    ones = parsed.get("ones")
    if not ones:
        return None, None, "1X2 line not confidently detected."
    p1, px, p2 = ones
    if p1 < p2:
        return "P1", p1, reason
    elif p2 < p1:
        return "P2", p2, reason
    else:
        return "X", px, reason

# ---------- Telegram helpers ----------
async def download_telegram_file(photo, bot_instance):
    file_obj = await photo.get_file()
    bio = BytesIO()
    try:
        await file_obj.download_to_memory(out=bio)
        return bio.getvalue()
    except TypeError:
        # на некоторых сборках PTB
        await file_obj.download(out=bio)
        return bio.getvalue()
    except Exception:
        fp = getattr(file_obj, "file_path", None)
        if fp:
            # используем модульный 'requests' если он доступен
            try:
                if requests:
                    r = requests.get(fp, timeout=20)
                    r.raise_for_status()
                    return r.content
            except Exception:
                logger.exception("Direct GET via requests failed")

            # фолбэк без requests
            try:
                from urllib.request import urlopen
                with urlopen(fp, timeout=20) as resp:
                    return resp.read()
            except Exception:
                logger.exception("Direct GET via urllib failed")
        raise

# ---------- Buttons ----------
def build_registration_url(tg_id):
    if BASE_URL:
        return BASE_URL.rstrip('/') + f'/r/{tg_id}'
    if not REFERRAL_LINK:
        return "https://example.com/register"
    parsed = urlparse(REFERRAL_LINK)
    params = dict(parse_qsl(parsed.query))
    params['sub1'] = str(tg_id)
    new_parsed = parsed._replace(query=urlencode(params))
    return urlunparse(new_parsed)

def reg_buttons(tg_id, lang="en"):
    reg_url = build_registration_url(tg_id)
    btn_register = InlineKeyboardButton(get_text(lang, "register_btn"), url=reg_url)
    btn_check_reg = InlineKeyboardButton(get_text(lang, "check_registration_btn"), callback_data="check_registration")
    return InlineKeyboardMarkup([[btn_register], [btn_check_reg]])

def deposit_buttons(tg_id, lang="en"):
    # Сохраняем функцию, но больше нигде не используем (депозит отключен)
    dep_url = build_registration_url(tg_id)
    btn_deposit = InlineKeyboardButton(get_text(lang, "make_deposit_btn"), url=dep_url)
    btn_check_dep = InlineKeyboardButton(get_text(lang, "check_deposit_btn"), callback_data="check_deposit")
    return InlineKeyboardMarkup([[btn_deposit], [btn_check_dep]])

def subscribe_buttons(lang="en"):
    btn = InlineKeyboardButton(get_text(lang, "subscribe_btn"), url=OWNER_TG_LINK)
    return InlineKeyboardMarkup([[btn]])

def bet_buttons(tg_id):
    """
    Локализованная кнопка «Сделать ставку» (текст берётся из языка пользователя в БД),
    ведёт на партнёрскую ссылку с sub1=tg_id.
    """
    u = get_user(tg_id) or {}
    lang = (u.get("language") or "en")
    url = build_registration_url(tg_id)
    btn = InlineKeyboardButton(get_text(lang, "place_bet_btn"), url=url)
    return InlineKeyboardMarkup([[btn]])

# ---------- Handlers ----------
async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user.id, user.username or user.first_name, language="en")
    kb = []
    row = []
    for display, code in SUPPORTED_LANGS:
        row.append(InlineKeyboardButton(display, callback_data=f"lang:{code}"))
        if len(row) >= 3:
            kb.append(row); row = []
    if row:
        kb.append(row)
    await update.message.reply_text(get_text("en", "welcome_choice"), reply_markup=InlineKeyboardMarkup(kb))

# BEGIN PATCH C (callback_handler)
async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        q = update.callback_query
        if not q:
            return
        await q.answer()
        data = (q.data or "").strip()
        user = q.from_user
        uid = user.id
        ensure_user(uid, user.username or (user.first_name or ""))

        if data.startswith("lang:"):
            code = data.split(":", 1)[1]
            if code not in TRANSLATIONS:
                code = "en"
            set_language(uid, code)
            await q.message.reply_text(
                get_text(code, "registered_prompt"),
                reply_markup=reg_buttons(uid, lang=code)
            )
            return

        if data == "check_registration":
            u = get_user(uid) or {"language": "en"}
            lang = u.get("language", "en")
            if u.get("registered"):
                # После подтверждённой регистрации сразу сообщаем о бесплатных прогнозах
                await q.message.reply_text(get_text(lang, "deposit_confirmed", n=FREE_PREDICTIONS))
            else:
                await q.message.reply_text(
                    get_text(lang, "registered_prompt"),
                    reply_markup=reg_buttons(uid, lang=lang)
                )
            return

        if data == "check_deposit":
            # Депозит отключён — возвращаем то же инфо о бесплатных прогнозах
            u = get_user(uid) or {"language": "en"}
            lang = u.get("language", "en")
            await q.message.reply_text(get_text(lang, "deposit_confirmed", n=FREE_PREDICTIONS))
            return

        logger.info("Unhandled callback: %s", data)
    except Exception:
        logger.exception("callback_handler error")
# END PATCH C

def parse_with_roi_and_rotations(img_bytes):
    roi_bytes = crop_match_result_area(img_bytes)
    if not roi_bytes:
        parsed = parse_teams_and_odds_from_image(img_bytes, strict=False)
        logger.info("PARSED (no ROI fallback): %s", parsed)
    else:
        parsed = parse_teams_and_odds_from_image(roi_bytes, strict=True)
        logger.info("PARSED: %s", parsed)

    # ROI rotations только если ROI есть
    if roi_bytes and not (parsed.get("ones")):
        try:
            pil_roi = Image.open(BytesIO(roi_bytes)).convert("RGB")
            for angle in (90, -90, 180):
                buf = BytesIO()
                pil_roi.rotate(angle, expand=True).save(buf, "PNG")
                p2 = parse_teams_and_odds_from_image(buf.getvalue(), strict=True)
                logger.info("PARSED rotated %s: %s", angle, p2)
                if p2.get("ones"):
                    parsed = p2
                    break
        except Exception:
            logger.debug("ROI rotations failed", exc_info=True)

    # Финальный фолбэк — весь кадр
    if not (parsed and parsed.get("ones")):
        p3 = parse_teams_and_odds_from_image(img_bytes, strict=False)
        logger.info("PARSED fallback full image: %s", p3)
        if p3.get("ones"):
            parsed = p3

    return parsed

# BEGIN PATCH B (photo_handler) — депозит отключён
async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user.id, user.username or user.first_name)
    u = get_user(user.id)
    lang = (u.get("language") if u else "en") or "en"

    # Только проверка регистрации. Депозит полностью убран.
    if not (u and u.get("registered")):
        await update.message.reply_text(
            get_text(lang, "must_register"),
            reply_markup=reg_buttons(user.id, lang=lang),
        )
        return

    free_limit = int(FREE_PREDICTIONS) + int(u.get("bonus", 0) or 0)
    used = int(u.get("free_used", 0) or 0)
    if free_limit - used <= 0:
        await update.message.reply_text(
            get_text(lang, "subscribe_prompt"),
            reply_markup=subscribe_buttons(lang=lang),
        )
        return

    msg = await update.message.reply_text(get_text(lang, "analyzing"))

    try:
        photo = update.message.photo[-1]
        img_bytes = await download_telegram_file(photo, bot_instance=context.bot)

        loop = asyncio.get_running_loop()
        parsed = await loop.run_in_executor(ocr_pool, parse_with_roi_and_rotations, img_bytes)

        if not (parsed and parsed.get("ones")):
            await msg.edit_text(get_text(lang, "no_ocr"))
            return

        p1, px, p2 = parsed["ones"]

        if (p1 is not None) and (p2 is not None):
            if p1 < p2:
                pick = "P1"; odd_val_final = p1
            elif p2 < p1:
                pick = "P2"; odd_val_final = p2
            else:
                pick = "X"; odd_val_final = px
        else:
            await msg.edit_text(get_text(lang, "no_ocr"))
            return

        reason = "After careful analysis of last matches results, position of teams in the tournament, disqualifications and injuries of players., and bookmaker odds/market movement, the edge is on {pick}."

        teams = parsed.get("teams") or (None, None)
        lbl = {"P1": "P1", "P2": "P2", "X": "Draw"}
        if lang == "ru":
            lbl = {"P1": "П1", "P2": "П2", "X": "Ничья"}

        def _clean_for_output(s: str|None) -> str|None:
            if not s:
                return None
            s2 = re.sub(r"[^A-Za-zА-Яа-я\u4e00-\u9fff '\-]", " ", s)
            s2 = re.sub(r"\s+", " ", s2).strip()
            # отсечение типового мусора
            low = s2.lower()
            bad = ("готово","telegram","меню","главная","казино","money","free",
                   "тотал","двойной","шанс","результат","матча","футбол","лига","чемпионов")
            if any(b in low for b in bad):
                return None
            if len(re.findall(r"[A-Za-zА-Яа-я\u4e00-\u9fff]", s2)) < 2:
                return None
            if len(s2) > 32:
                return None
            return s2

        if pick == "P1":
            pref_name = _clean_for_output(teams[0])
        elif pick == "P2":
            pref_name = _clean_for_output(teams[1])
        else:
            pref_name = None

        display_name = pref_name if pref_name else lbl[pick]
        coeff_text = f" ({odd_val_final:.2f})" if (odd_val_final is not None) else " (N/A)"

        reason_tpl = get_text(lang, "reason_template")
        reason = reason_tpl.format(pick=display_name)

        used_after = inc_free_used(user.id)
        free_limit = int(FREE_PREDICTIONS) + int(u.get("bonus", 0) or 0)
        remaining_after = max(0, free_limit - used_after)

        save_event(user.id, parsed.get("raw"), pick, odd_val_final, reason, True)

        analysis_text = (
            f"{get_text(lang, 'recommendation_prefix')} {display_name}{coeff_text}\n"
            f"{get_text(lang, 'reason_prefix')} {reason}\n"
            f"{get_text(lang, 'free_used')} {used_after}/{free_limit}"
        )
        # Показываем локализованную кнопку «Сделать ставку»
        await msg.edit_text(analysis_text, reply_markup=bet_buttons(user.id))

        if remaining_after == 0:
            await update.message.reply_text(
                get_text(lang, "subscribe_prompt"),
                reply_markup=subscribe_buttons(lang=lang),
            )

    except Exception as e:
        logger.exception("photo_handler error: %s", e)
        try:
            await msg.edit_text(get_text(lang, "parse_error").format(err=e))
        except Exception:
            pass

# END PATCH B

async def last_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user.id, user.username or user.first_name)
    u = get_user(user.id)
    lang = (u.get("language") if u else "en") or "en"
    rows = get_last_events(user.id, limit=5)
    if not rows:
        await update.message.reply_text(get_text(lang, "last_no_events"))
        return
    header = get_text(lang, "last_header", n=len(rows))
    parts = [header]
    for r in rows:
        created_at, pick, odds, reason, h = r
        odds_display = odds if odds else "N/A"
        parts.append(f"- {created_at.split('T')[0]}: {pick} {odds_display} [{h[:10]}]")
    await update.message.reply_text("\n".join(parts))

async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    # чтобы не каждый мог смотреть
    if user.id not in OWNER_TG_IDS:
        await update.message.reply_text("❌ You are not allowed to view stats.")
        return

    stats = get_users_stats()
    text = (
        "📊 Bot stats:\n"
        f"👥 Total users: {stats['total']}\n"
        f"📝 Registered (postback): {stats['registered']}\n"
        f"💰 Deposited: {stats['deposited']}\n"
    )
    await update.message.reply_text(text)

# ---------- Flask /postback endpoint ----------
@app.route("/postback", methods=["GET", "POST"])
def postback():
    """
    Postback from bookmaker/affiliate. Expected params: sub1 (tg_id) and event/status text.
    Verifies POSTBACK_SECRET if set. Sends synchronous Telegram message via requests.

    Депозит отключён: на событие регистрации сразу сообщаем о бесплатных прогнозах,
    события депозита игнорируем.
    """
    try:
        data = request.values.to_dict() if request.values else {}
        secret = data.get("secret") or data.get("key") or request.headers.get("X-Secret") or ""
        if POSTBACK_SECRET and secret != POSTBACK_SECRET:
            logger.warning("Invalid postback secret")
            return jsonify({"ok": False, "reason": "invalid secret"}), 403

        sub = data.get("sub1") or data.get("user_id") or data.get("subid") or data.get("clickid")
        event = (data.get("event") or data.get("status") or data.get("action") or "").lower()

        if sub and str(sub).isdigit():
            tg_id = int(sub)
            ensure_user(tg_id)
            user = get_user(tg_id) or {"language": "en"}
            lang = user.get("language", "en") or "en"

            import requests as _req
            if "reg" in event or "registration" in event:
                set_registered(tg_id, True)
                # Сразу сообщаем о бесплатных прогнозах (без упоминания депозита)
                try:
                    _req.post(
                        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                        data={"chat_id": tg_id, "text": get_text(lang, "deposit_confirmed", n=FREE_PREDICTIONS)}
                    )
                except Exception:
                    logger.exception("Failed to notify user after registration postback.")

            # Любые события депозита мы игнорируем, чтобы пользователь не видел сообщений про депозит
            return jsonify({"ok": True})
        return jsonify({"ok": False, "reason": "no sub"}), 400
    except Exception:
        logger.exception("postback error")
        return jsonify({"ok": False, "reason": "internal error"}), 500

@app.route("/r/<subid>", methods=["GET"])
def referral_redirect(subid):
    if not REFERRAL_LINK:
        return "Referral link not configured on the bot (.env REFERRAL_LINK missing).", 500
    parsed = urlparse(REFERRAL_LINK)
    params = dict(parse_qsl(parsed.query))
    params['sub1'] = str(subid)
    new_parsed = parsed._replace(query=urlencode(params))
    redirect_url = urlunparse(new_parsed)
    logger.info("Referral redirect: subid=%s -> %s", subid, redirect_url)
    return redirect(redirect_url, code=302)

# ---------- Admin commands ----------
async def grant_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user.id not in OWNER_TG_IDS:
        await update.message.reply_text(get_text('en', 'not_authorized'))
        return
    args = context.args or []
    if len(args) < 2:
        await update.message.reply_text(get_text('en', 'grant_usage'))
        return
    try:
        tg = int(args[0])
        n = int(args[1])
    except Exception:
        await update.message.reply_text(get_text('en', 'grant_usage'))
        return
    new = grant_bonus(tg, n)
    await update.message.reply_text(get_text('en', 'grant_success', n=n, tg=tg, bonus=new))

async def grant_random_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user.id not in OWNER_TG_IDS:
        await update.message.reply_text(get_text('en', 'not_authorized'))
        return
    args = context.args or []
    try:
        n = int(args[0]) if args else 1
    except Exception:
        await update.message.reply_text(get_text('en', 'grant_random_usage'))
        return
    tg, new = grant_random_bonus(n)
    if tg is None:
        await update.message.reply_text("No registered users to grant.")
        return
    await update.message.reply_text(get_text('en', 'grant_random_success', n=n, tg=tg, bonus=new))

# ---------- Runner ----------
def run_flask_in_thread():
    def _run():
        try:
            try:
                import waitress
                logger.info("Starting Flask via waitress on 0.0.0.0:%s", FLASK_PORT)
                waitress.serve(app, host="0.0.0.0", port=FLASK_PORT)
            except Exception:
                logger.info("Starting Flask builtin on 0.0.0.0:%s", FLASK_PORT)
                app.run(host="0.0.0.0", port=FLASK_PORT, debug=False, use_reloader=False)
        except Exception:
            logger.exception("Flask thread failed")
    t = threading.Thread(target=_run, daemon=True)
    t.start()

def main():
    ensure_db()
    run_flask_in_thread()
    if not TELEGRAM_BOT_TOKEN:
        logger.error("TELEGRAM_BOT_TOKEN is not set in .env")
        return

    app_tel = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).concurrent_updates(True).build()
    app_tel.add_handler(CommandHandler("start", start_cmd))
    app_tel.add_handler(CallbackQueryHandler(callback_handler))
    app_tel.add_handler(MessageHandler(filters.PHOTO, photo_handler))
    app_tel.add_handler(CommandHandler("last", last_cmd))
    app_tel.add_handler(CommandHandler("stats", stats_cmd))
    app_tel.add_handler(CommandHandler("grant", grant_cmd))
    app_tel.add_handler(CommandHandler("grant_random", grant_random_cmd))

    logger.info("Telegram bot starting (polling)...")
    try:
        app_tel.run_polling(
            stop_signals=None,
            drop_pending_updates=False,
            read_timeout=20,
            write_timeout=20,
        )

    except TgTimedOut:
        logger.warning("Polling timed out during shutdown — ignored.")

if __name__ == "__main__":
    main()