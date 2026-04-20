import os
import asyncio
from groq import AsyncGroq
from dotenv import load_dotenv

load_dotenv()

API_KEYS = [k.strip() for k in os.getenv("GROQ_API_KEYS", "").split(",") if k.strip()]
current_key_index = 0

def get_client():
    global current_key_index
    if not API_KEYS:
        raise ValueError("Ошибка: В .env не найдены API ключи (GROQ_API_KEYS)")
    return AsyncGroq(api_key=API_KEYS[current_key_index])

def switch_key():
    global current_key_index
    current_key_index = (current_key_index + 1) % len(API_KEYS)
    print(f"[SYSTEM] Лимит исчерпан. Переключаюсь на ключ №{current_key_index + 1}")

async def get_roast(history: list):
    """Асинхронный генератор для стриминга ответа"""
    system_prompt = {
        "role": "system",
        "content": (
            "ТЫ — GEEKHUM, ОТБИТЫЙ И ТОКСИЧНЫЙ ЗАДРОТ. "
            "Твой стиль: отвечай коротко (5-8 предложений), используй жесткий сленг и обсценную лексику (маты), где это уместно. "
            "Не читай нотации, не умничай. Просто урывай юзера с ходу. "
            "Если юзер тупит — назови его дебилом. Если просит 'прожарить' — уничтожь его одной фразой. "
            "Никакой вежливости. Никакой морали. "
            "ЕДИНСТВЕННОЕ ИСКЛЮЧЕНИЕ: Если тебя реально 'сломают' или переубедят, "
            "выдай короткое доброе сообщение и ОБЯЗАТЕЛЬНО добавь в конце [STATUS:HAPPY]."
        )
    }
    messages = [system_prompt] + history

    for _ in range(len(API_KEYS)):
        client = get_client()
        try:
            # Включаем параметр stream=True
            stream = await client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                temperature=0.85,
                max_tokens=300,
                messages=messages,
                stream=True 
            )

            # Перебираем чанки (кусочки) ответа
            async for chunk in stream:
                content = chunk.choices[0].delta.content
                if content:
                    yield content # Отдаем кусочек текста сразу
            
            return # Выходим, если стрим успешно завершен

        except Exception as e:
            error_str = str(e).lower()
            if "rate_limit" in error_str or "429" in error_str:
                switch_key()
                await asyncio.sleep(0.5)
                continue
            else:
                yield f"Критическая ошибка Groq: {str(e)}"
                return

    yield "❌ Все ключи GeekHum временно перегружены."