import os

# Токен берётся из переменной окружения BOT_TOKEN (не хранится в репозитории).
# Локально можно задать: $env:BOT_TOKEN="ваш_токен"; python bot.py
BOT_TOKEN = os.getenv("BOT_TOKEN", "")

# Путь к файлу базы данных
DB_PATH = os.getenv("DB_PATH", "dating_bot.db")
