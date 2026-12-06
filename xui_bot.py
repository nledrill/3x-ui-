"""
Telegram-бот: присылаешь "IP пароль", он по SSH ставит 3x-ui
и возвращает адрес панели, логин и пароль.

Установка:
    pip install aiogram asyncssh
Запуск:
    export BOT_TOKEN="токен от @BotFather"
    export ALLOWED_IDS="123456789,987654321"   # твой Telegram ID и друзей
    python xui_bot.py
"""
import asyncio
import logging
import os
import re
import secrets
import string

import asyncssh
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message

TOKEN = os.environ["BOT_TOKEN"]
ALLOWED = {int(x) for x in os.environ.get("ALLOWED_IDS", "").split(",") if x.strip()}

INSTALL_URL = "https://raw.githubusercontent.com/mhsanaei/3x-ui/master/install.sh"
IP_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")

bot = Bot(TOKEN)
dp = Dispatcher()
busy = asyncio.Semaphore(2)  # не больше 2 установок одновременно


def rnd(n: int, alphabet: str = string.ascii_letters + string.digits) -> str:
    return "".join(secrets.choice(alphabet) for _ in range(n))


async def install_xui(ip: str, password: str) -> dict:
    user, pwd = rnd(8), rnd(16)
    port = secrets.randbelow(40000) + 20000
    path = rnd(12, string.ascii_lowercase + string.digits)

    async with asyncssh.connect(
        ip,
        username="root",
        password=password,
        known_hosts=None,
        connect_timeout=20,
    ) as conn:
        # 1. установка (на вопрос про порт отвечаем "n")
        cmd = (
            "export DEBIAN_FRONTEND=noninteractive; "
            f"curl -Ls {INSTALL_URL} -o /tmp/xui_install.sh && "
            "printf 'n\\n' | bash /tmp/xui_install.sh"
        )
        r = await asyncio.wait_for(conn.run(cmd, check=False), timeout=600)
        if r.exit_status != 0:
            tail = (r.stdout or "")[-500:] + (r.stderr or "")[-500:]
            raise RuntimeError(f"Установщик завершился с ошибкой:\n{tail}")

        # 2. задаём свои логин, пароль, порт и путь панели
        cmd = (
            f"/usr/local/x-ui/x-ui setting -username {user} -password {pwd} "
            f"-port {port} -webBasePath /{path}/ && systemctl restart x-ui"
        )
        r = await asyncio.wait_for(conn.run(cmd, check=False), timeout=60)
        if r.exit_status != 0:
            raise RuntimeError(f"Не удалось задать настройки панели:\n{r.stderr[-500:]}")

    return {"url": f"http://{ip}:{port}/{path}/", "user": user, "pwd": pwd, "port": port}


@dp.message(Command("start"))
async def start(m: Message):
    if ALLOWED and m.from_user.id not in ALLOWED:
        return await m.answer("Нет доступа.")
    await m.answer(
        "Пришли одним сообщением:\n<code>IP пароль_root</code>\n\n"
        "Я поставлю 3x-ui и пришлю данные для входа. "
        "Сообщение с паролем я сразу удалю.",
        parse_mode="HTML",
    )


@dp.message()
async def handle(m: Message):
    if ALLOWED and m.from_user.id not in ALLOWED:
        return await m.answer("Нет доступа.")

    parts = (m.text or "").split(maxsplit=1)
    if len(parts) != 2 or not IP_RE.match(parts[0]):
        return await m.answer("Формат: IP пароль\nНапример: 1.2.3.4 MyPassword")
    ip, password = parts

    try:
        await m.delete()  # убираем пароль из чата
    except Exception:
        pass

    status = await m.answer(f"Подключаюсь к {ip} и ставлю 3x-ui, это займёт 1-3 минуты...")
    async with busy:
        try:
            info = await install_xui(ip, password)
        except asyncssh.PermissionDenied:
            return await status.edit_text("Неверный логин или пароль root.")
        except (OSError, asyncio.TimeoutError, asyncssh.Error) as e:
            return await status.edit_text(f"Не получилось подключиться или установить: {e}")
        except Exception as e:
            logging.exception("install failed")
            return await status.edit_text(f"Ошибка: {e}")

    await status.edit_text(
        "Готово.\n\n"
        f"Панель: <code>{info['url']}</code>\n"
        f"Логин: <code>{info['user']}</code>\n"
        f"Пароль: <code>{info['pwd']}</code>\n\n"
        "Дальше: создай inbound (VLESS + Reality, порт 443) и смени пароль root на сервере командой <code>passwd</code>.",
        parse_mode="HTML",
    )


async def health(_request):
    return web.Response(text="ok")


async def start_web():
    # мини-сайт, чтобы Render (Web Service) видел, что сервис живой
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", "10000"))
    await web.TCPSite(runner, "0.0.0.0", port).start()


async def main():
    logging.basicConfig(level=logging.INFO)
    await start_web()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
