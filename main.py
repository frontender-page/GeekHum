from fastapi import FastAPI, Form, Request, Response, BackgroundTasks, HTTPException, Body, Depends, status
from pydantic import BaseModel, EmailStr, Field
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
import utils  
import database
import confirm
import re
from typing import Optional, List
from urllib.parse import quote, unquote
from pydantic import ValidationError
from apscheduler.schedulers.background import BackgroundScheduler

import sqlite3
from database import get_all_users, get_flagged_users
import os
from dotenv import load_dotenv 
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
DB_NAME = 'geekhum.db'
load_dotenv()

GMAIL_USER = os.getenv("GMAIL_USER")
GMAIL_PASS = os.getenv("GMAIL_PASS")

# Это можно вынести в отдельный файл config.py


app = FastAPI()

# --- ПЛАНИРОВЩИК ---
scheduler = BackgroundScheduler()
scheduler.add_job(database.reset_daily_limits, 'cron', hour=11, minute=0)
scheduler.start()

# --- МОДЕЛИ ДАННЫХ ---
class ChatMessage(BaseModel):
    role: str
    content: str = Field(..., min_length=1, max_length=1000)  # Минимальная валидация на уровне Pydantic

class ChatRequest(BaseModel):
    history: List[ChatMessage]

class RegSchema(BaseModel):
    username: str = Field(min_length=3, max_length=20)
    email: EmailStr
    password: str = Field(min_length=8)

# --- ГЛОБАЛЬНЫЕ НАСТРОЙКИ ---
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")
database.init_db()

pending_users = {}

# --- ХЕЛПЕРЫ ---
def get_current_user(request: Request):
    # 1. Вытягиваем юзера из кук
    raw_user = request.cookies.get("session_user") 
    if not raw_user:
        return None

    try:
        # 2. Декодируем имя (на случай кириллицы или спецсимволов)
        username = unquote(raw_user)
        
        # 3. Подключаемся к базе САМИ, чтобы гарантировать Row_factory
        conn = sqlite3.connect('geekhum.db')
        
        # Это самое важное — теперь ты сможешь писать user['username']
        conn.row_factory = sqlite3.Row 
        
        cursor = conn.cursor()
        # Выбираем всё по нику
        user = cursor.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone()
        
        conn.close()
        
        # 4. Возвращаем объект юзера (или None, если не нашли в БД)
        return user

    except Exception as e:
        print(f"Критическая ошибка получения юзера: {e}")
        return None

# --- РОУТЫ СТРАНИЦ ---

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    user_data = get_current_user(request)
    if user_data:
        return RedirectResponse(url="/profile")
    return templates.TemplateResponse("index.html", {
        "request": request,
        "is_auth": user_data is not None,
        "username": user_data[1] if user_data else None
    })



def get_db_connection():
    conn = sqlite3.connect('geekhum.db')
    conn.row_factory = sqlite3.Row  # Это позволит писать user['role'] вместо user[2]
    return conn

# Список всех скинов (пропиши их тут один раз)
SKINS_DATA = [
    {"id": 1, "name": "Standard", "rarity": "common", "preview_text": "ЮЗЕР УНИЧТОЖЕН", "description": "Базовый стиль для всех."},
    {"id": 2, "name": "Neon Stream", "rarity": "rare", "preview_text": "ПОТОК НЕОНА", "description": "Для активных чатеров."},
    {"id": 3, "name": "White Hat", "rarity": "mythic", "preview_text": "СИСТЕМА ВЗЛОМАНА", "description": "За найденные баги."},
    {"id": 4, "name": "Softie", "rarity": "epic", "preview_text": "ДОБРЯК", "description": "Секретный скин."}
]

# 1. Страница Арсенала
@app.get("/armory", response_class=HTMLResponse)
async def armory_page(request: Request):
    user_data = get_current_user(request)
    if not user_data:
        return RedirectResponse(url="/login")

    # Вытаскиваем данные из Row объекта по именам колонок
    unlocked_raw = user_data['unlocked_skins'] or "1"
    unlocked_ids = [int(i) for i in str(unlocked_raw).split(',')]

    if 1 not in unlocked_ids:
        unlocked_ids.append(1)

    return templates.TemplateResponse("armory.html", {
        "request": request,
        "username": user_data['username'],
        "role": user_data['role'],
        "active_id": user_data['active_killchat_id'],
        "unlocked_ids": unlocked_ids,
        "all_skins": SKINS_DATA
    })
class SkinRequest(BaseModel):
    skin_id: int


# 2. Роут смены скина
@app.post("/set-killchat")
async def set_skin(request: Request, data: SkinRequest):
    # Получаем РЕАЛЬНОГО юзера, а не "1"
    user = get_current_user(request)
    if not user:
        return JSONResponse(status_code=401, content={"message": "Не авторизован"})
    
    # Теперь достаем данные из Row объекта по ключам
    unlocked_raw = user['unlocked_skins']
    unlocked_ids = [int(i) for i in str(unlocked_raw).split(',')]

    if data.skin_id not in unlocked_ids:
        # Если ты админ — разрешаем даже если не куплено (для тестов)
        if user['role'] not in ['admin', 'Dev']:
            return JSONResponse(status_code=403, content={"message": "Скин заблокирован"})

    # Обновляем в базе через твой ник
    conn = get_db_connection()
    conn.execute('UPDATE users SET active_killchat_id = ? WHERE username = ?', 
                 (data.skin_id, user['username']))
    conn.commit()
    conn.close()
    
    return {"status": "success"}

@app.get("/chat")
async def chat_page(request: Request):
    user_data = get_current_user(request)
    if not user_data:
        return RedirectResponse(url="/register", status_code=303)
    return templates.TemplateResponse("chat.html", {
        "request": request,
        "username": user_data['username'],
        "role": user_data['role']
    })

@app.get("/profile")
async def get_profile(request: Request):
    user_data = get_current_user(request)
    if not user_data:
        return RedirectResponse(url="/login")
    
    # Обращаемся по ИМЕНАМ (ключам), которые мы прописали в database.py
    return templates.TemplateResponse("profile.html", {
        "request": request,
        "username": user_data['username'],
        "role": user_data['role'],
        "requests_count": user_data['requests_count'],
        "today_count": user_data['requests_today'],
        "api_key": user_data['api_key']
    })

@app.get("/developers")
async def developers_page(request: Request):
    user_data = get_current_user(request)
    if not user_data:
        return RedirectResponse(url="/login")
    
    return templates.TemplateResponse("developers.html", {
        "request": request,
        "api_key": user_data['api_key'], # Наш новый API-ключ!
        "role": user_data['role'],
        "username": user_data['username']
    })

# --- АВТОРИЗАЦИЯ И РЕГИСТРАЦИЯ ---

@app.get("/achievements", response_class=HTMLResponse)
async def achievements_page(request: Request):
    user_data = get_current_user(request)
    if not user_data:
        return RedirectResponse(url="/login")
    
    return templates.TemplateResponse("achievements.html", {
        "request": request,
        "username": user_data['username'],
        "role": user_data['role'],
        "requests_count": user_data['requests_count'],
    })

def send_email_notification(user_name, user_email, user_message):
    # Данные берутся из переменных, которые мы загрузили выше
    sender_email = GMAIL_USER
    app_password = GMAIL_PASS
    receiver_email = GMAIL_USER # Отправляем сами себе на почту сайта

    if not sender_email or not app_password:
        print("Ошибка: Переменные окружения GMAIL_USER или GMAIL_PASS не найдены!")
        return False

    msg = MIMEMultipart()
    msg['From'] = f"GeekHum Form <{sender_email}>"
    msg['To'] = receiver_email
    msg['Subject'] = f"🔥 Новый панч от {user_name}"

    body = f"""
    Эй, админ, тут новый запрос через GeekHum:
    
    Имя: {user_name}
    Почта юзера: {user_email}
    
    Текст сообщения:
    {user_message}
    """
    msg.attach(MIMEText(body, 'plain'))

    try:
        # Коннект к Gmail
        with smtplib.SMTP('smtp.gmail.com', 587) as server:
            server.starttls()
            server.login(sender_email, app_password)
            server.send_message(msg)
        return True
    except Exception as e:
        print(f"Критическая ошибка отправки: {e}")
        return False

@app.post("/send-message")
async def handle_contact_form(
    name: str = Form(...), 
    email: str = Form(...), 
    message: str = Form(...)
):
    # Валидация (мини-проверка на пустоту, хотя FastAPI Form(...) это делает сам)
    if not name or not email or not message:
        return JSONResponse(
            status_code=400, 
            content={"status": "error", "message": "Заполни все поля, хакер."}
        )

    # Запуск отправки
    success = send_email_notification(name, email, message)
    
    if success:
        return JSONResponse(
            content={"status": "success", "message": "Панч доставлен админу следи за указаной почтой! Админ скоро ответит"}
        )
    else:
        return JSONResponse(
            status_code=500, 
            content={"status": "error", "message": "Ошибка отправки. Проверь настройки SMTP."}
        )

# --- РЕГИСТРАЦИЯ (ОТОБРАЖЕНИЕ СТРАНИЦЫ) ---
@app.get("/register", response_class=HTMLResponse)
async def reg_page(request: Request):
    return templates.TemplateResponse("register.html", {"request": request})

# --- РЕГИСТРАЦИЯ (ОБРАБОТКА ДАННЫХ) ---
@app.post("/register")
async def register_user(background_tasks: BackgroundTasks, username: str = Form(...), email: str = Form(...), password: str = Form(...)):
    if database.is_payload_dangerous("Guest", username, "Reg:Name") or database.is_payload_dangerous("Guest", email, "Reg:Email"):
        raise HTTPException(status_code=400, detail="Security error")

    try:
        user_data = RegSchema(username=username, email=email, password=password)
        code = confirm.generate_code()
        pending_users[user_data.email] = {"username": user_data.username, "password": user_data.password, "code": code}
        background_tasks.add_task(confirm.send_confirmation_email, user_data.email, code)
        return RedirectResponse(url=f"/verify?email={user_data.email}", status_code=303)
    except ValidationError as e:
        raise HTTPException(status_code=400, detail=f"Ошибка: {e.errors()[0]['msg']}")

# --- ПОДТВЕРЖДЕНИЕ (ОТОБРАЖЕНИЕ СТРАНИЦЫ) ---
@app.get("/verify", response_class=HTMLResponse)
async def verify_page(request: Request, email: str):
    return templates.TemplateResponse("verify.html", {"request": request, "email": email})

# --- ПОДТВЕРЖДЕНИЕ (ПРОВЕРКА КОДА) ---
@app.post("/verify")
async def check_verification_code(email: str = Form(...), user_code: str = Form(...)):
    user_data = pending_users.get(email)
    if not user_data: 
        return "Сессия истекла. Попробуйте зарегистрироваться заново."

    if str(user_data["code"]) == str(user_code):
        database.add_user(user_data["username"], user_data["password"], email)
        del pending_users[email]
        
        response = RedirectResponse(url="/profile", status_code=303)
        # Сразу логиним юзера после успешного подтверждения
        response.set_cookie(key="session_user", value=quote(user_data["username"]), httponly=True)
        return response
    
    return "НЕВЕРНЫЙ КОД."

# --- ВХОД (ОТОБРАЖЕНИЕ СТРАНИЦЫ) ---
@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})

# --- ВХОД (ОБРАБОТКА ЛОГИНА) ---
@app.post("/login")
async def login_user(request: Request, username: str = Form(...), password: str = Form(...)):
    if database.is_payload_dangerous(username, username, context="Login Attempt"):
        return templates.TemplateResponse("login.html", {"request": request, "error": "Доступ заблокирован."})

    user = database.verify_user(username, password)
    if user:
        response = RedirectResponse(url="/profile", status_code=303)
        response.set_cookie(key="session_user", value=quote(username), httponly=True, max_age=86400)
        return response
    
    return templates.TemplateResponse("login.html", {"request": request, "error": "Неверный логин или пароль."})

@app.get("/logout")
async def logout():
    response = RedirectResponse(url="/", status_code=303)
    response.delete_cookie("session_user") # Исправлено имя куки
    return response

# --- API И НЕЙРОНКА ---


@app.post("/burn")
async def burn_text(request: Request, data: ChatRequest):
    # 1. Получаем данные пользователя
    user_row = get_current_user(request)
    if not user_row: 
        return JSONResponse(status_code=401, content={"detail": "Auth required"})

    user_data = dict(user_row)
    username = user_data['username']
    role = user_data['role']
    today_count = user_data['requests_today']
    active_id = user_data['active_killchat_id']
    
    # 2. Мапим стили
    styles = {1: "common-style", 2: "rare-style", 3: "mythic-style", 4: "epic-style"}
    current_css = styles.get(active_id, "common-style")

    # 3. Базовые проверки
    if data.history and database.is_payload_dangerous(username, data.history[-1].content, "AI Chat"):
        return JSONResponse(content={"reply": "⚠️ Запрос отклонен.", "style_class": "common-style"})

    if role == "Banned": 
        return JSONResponse(content={"reply": "❌ Заблокирован.", "style_class": "common-style"})

    if role != "Dev":
        limit = 200 if role == "admin" else 100
        if today_count >= limit: 
            return JSONResponse(content={"reply": f"⛔ Лимит ({limit}). Жди до 11:00", "style_class": "common-style"})

    # 4. Генератор потока (внутренняя функция)
    async def event_generator():
        full_reply = ""
        history_list = [msg.model_dump() for msg in data.history]

        try:
            # Используем твой новый асинхронный генератор из utils
            async for chunk in utils.get_roast(history_list):
                full_reply += chunk
                # Отправляем кусок текста фронтенду сразу
                # Мы шлем это как текст, фронт будет его склеивать
                yield chunk 

            # --- ЛОГИКА ПОСЛЕ ЗАВЕРШЕНИЯ ГЕНЕРАЦИИ ---
            reply_lower = full_reply.lower().strip()
            is_happy = False

            if "[status:happy]" in reply_lower:
                is_happy = True
            
            if not is_happy:
                kind_keywords = ["извини", "прости", "любовь", "добрый", "котик", "мило", "понимаю", "обнимаю"]
                found_words = [w for w in kind_keywords if re.search(rf"\b{w}\b", reply_lower)]
                if len(found_words) >= 2:
                    is_happy = True

            if is_happy:
                unlocked_raw = user_data.get('unlocked_skins') or "1"
                unlocked_list = str(unlocked_raw).split(',')
                
                if "3" not in unlocked_list:
                    unlocked_list.append("3")
                    database.update_user_skins(username, ",".join(unlocked_list))
                    # Отправляем специальный сигнал в конце потока (опционально)
                    yield "\n\n✨ [СИСТЕМА]: Мифический килчат разблокирован!"

            # Обновляем статку
            database.update_user_stats(username)

        except Exception as e:
            print(f"STREAM ERROR: {e}")
            yield "💀 Ошибка генерации..."

    # 5. Возвращаем поток
    return StreamingResponse(
        event_generator(), 
        media_type="text/plain",
        headers={
            "X-Style-Class": current_css,
            "Access-Control-Expose-Headers": "X-Style-Class"  # КРИТИЧНО для JS
        }
    )

# --- ФРЕЙМВОРК API (ТО, ЧТО МЫ ДОБАВИЛИ) ---

@app.post("/api/v1/burn")
async def api_v1_burn(payload: dict = Body(...), x_api_key: str = Body(None)):
    # Если ключ не в Header, можно брать из Body для простоты
    user = database.get_user_by_api_key(x_api_key)
    if not user:
        raise HTTPException(status_code=403, detail="Invalid GeekHum Key")
    
    username, today_count = user[1], user[5]
    if today_count >= 100:
        raise HTTPException(status_code=429, detail="Limit reached")

    prompt = payload.get("prompt", "")
    reply = await utils.get_roast([{"role": "user", "content": prompt}])
    
    database.update_user_stats(username)
    return {"status": "success", "reply": reply}

# --- АДМИНКА ---
@app.get("/control", response_class=HTMLResponse)
async def control_panel(request: Request):
    # 1. Проверка авторизации через твою функцию
    user_data = get_current_user(request)
    if not user_data:
        return RedirectResponse(url="/login")
    
    # Проверка прав: u[2] — это role в твоем get_user/get_current_user
    if user_data['role'] not in ['admin', 'Dev']:
        return RedirectResponse(url="/profile")

    # 2. Получаем список всех пользователей через твою функцию из базы
    # Напомню твой порядок: 0:id, 1:username, 2:role, 3:email, 4:requests_count, 5:requests_today
    users_list = get_all_users()

    # 3. Считаем статистику для верхних карточек
    banned_count = len([u for u in users_list if u[2] == 'Banned'])
    # Считаем сумму всех requests_today (индекс 5)
    total_reqs_today = sum([u[5] for u in users_list if u[5] is not None])
    
    # Получаем список "флагнутых" (те, кто есть в логах безопасности)
    flagged = get_flagged_users()

    # 4. Получаем логи безопасности (названия колонок из твоего init_db)
    security_logs = []
    try:
        conn = sqlite3.connect('geekhum.db')
        cursor = conn.cursor()
        # Порядок: 0:id, 1:username, 2:attack_type, 3:payload, 4:timestamp
        cursor.execute("""
            SELECT id, username, attack_type, payload, timestamp 
            FROM security_logs 
            ORDER BY id DESC LIMIT 15
        """)
        security_logs = cursor.fetchall()
        conn.close()
    except Exception as e:
        print(f"Ошибка при чтении логов: {e}")

    # 5. Возвращаем шаблон со всеми данными
    return templates.TemplateResponse("control.html", {
        "request": request,
        "users": users_list,
        "username": user_data['username'],           # Твое имя пользователя для защиты
        "banned_count": banned_count,
        "total_requests_today": total_reqs_today,
        "flagged_users": flagged,
        "security_logs": security_logs
    })

@app.get("/contacts", response_class=HTMLResponse)
async def contacts_page(request: Request):
    # Логика проверки авторизации, чтобы хедер работал правильно
    user_data = get_current_user(request)
    return templates.TemplateResponse("contacts.html", {
        "request": request, 
        "is_auth": True if user_data else False
    })

@app.get("/api-docs", response_class=HTMLResponse)
async def api_docs(request: Request):
    user_data = get_current_user(request)
    # Если юзер есть, передаем его данные для шаблона
    is_auth = True if user_data else False
    username = user_data[1] if user_data else None
    
    return templates.TemplateResponse("api_landing.html", {
        "request": request, 
        "is_auth": is_auth, 
        "username": username
    })

# python3 -m uvicorn main:app --reload

