import random
import aiosmtplib
import ssl
import certifi
import os
from email.message import EmailMessage
from dotenv import load_dotenv

# Загружаем переменные из .env
load_dotenv()

SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 465
SENDER_EMAIL = os.getenv("GMAIL_USER")
SENDER_PASSWORD = os.getenv("GMAIL_PASS")

def generate_code():
    return "".join([str(random.randint(0, 9)) for _ in range(6)])

async def send_confirmation_email(recipient_email: str, code: str):
    # 1. СНАЧАЛА СОЗДАЕМ СООБЩЕНИЕ (теперь оно определено)
    message = EmailMessage()
    message["From"] = SENDER_EMAIL
    message["To"] = recipient_email
    message["Subject"] = "GEEKHUM // КОД ПОДТВЕРЖДЕНИЯ"
    
    text_content = f"Твой секретный код доступа к GEEKHUM: {code}"
    message.set_content(text_content)

    # 2. СОЗДАЕМ КОНТЕКСТ БЕЗОПАСНОСТИ
    context = ssl.create_default_context(cafile=certifi.where())

    # 3. ОТПРАВЛЯЕМ
    try:
        await aiosmtplib.send(
            message, # Передаем созданное выше сообщение
            hostname=SMTP_HOST,
            port=SMTP_PORT,
            use_tls=True,
            tls_context=context,
            username=SENDER_EMAIL,
            password=SENDER_PASSWORD
        )
        print(f"[OK] Код {code} отправлен на {recipient_email}")
        return True
    except Exception as e:
        print(f"[ERROR] Ошибка почты: {e}")
        return False