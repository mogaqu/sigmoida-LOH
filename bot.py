import asyncio, os, re, logging
import aiohttp
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.filters import Command
from aiogram.types import Message

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bot")

def ids(name: str) -> set[int]:
    return {int(x) for x in os.getenv(name, "").split(",") if x.strip()}

BOT_TOKEN = os.environ["BOT_TOKEN"]
SPACE_URL = os.environ["SPACE_URL"].rstrip("/")    # https://mogaqu1-sigmoida-chutok-qwen.hf.space
SPACE_KEY = os.getenv("SPACE_KEY", "")             # = API_SECRET в Space
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
WHITELIST = {OWNER_ID} | ids("WHITELIST_CHATS")    # тут проверок нет
ALWAYS_REPLY = ids("ALWAYS_REPLY_CHATS")           # группы, где бот отвечает на всё
PORT = int(os.getenv("PORT", "10000"))
SELF_URL = os.getenv("RENDER_EXTERNAL_URL", "")

CHECK_INPUT = True
TOX_T = 0.5               # мат / оскорбления / угрозы
DANG_T = 0.9              # "dangerous", срабатывает чаще
BLOCK_CONTROVERSIAL = False
MAX_IN = 1000

STUB_IN = "Это я обсуждать не буду."
STUB_OUT = "Ответ скрыт фильтром."

STOP_RE = re.compile(
    r"(хуй|хуе|пизд|трах|минет|сперм|оргазм|вагин|пенис|сиськ|соск|дроч|эрекц|шлюх|порно|хентай"
    r"|лоли|малолетк|школьниц|несовершеннолетн)", re.I)
SAFETY_RE = re.compile(r"Safety:\s*(Safe|Unsafe|Controversial)", re.I)
CAT_RE = re.compile(r"Categories:\s*(.+)")

session: aiohttp.ClientSession | None = None
BOT_NAME = ""

async def api(path: str, payload: dict, timeout: int = 60) -> dict:
    async with session.post(f"{SPACE_URL}{path}", json=payload,
                            headers={"x-api-key": SPACE_KEY},
                            timeout=aiohttp.ClientTimeout(total=timeout)) as r:
        r.raise_for_status()
        return await r.json()

async def tox_bad(text: str) -> bool:
    p = (await api("/tox", {"text": text}, 30))["scores"]
    toxic = max(1 - p[0], p[1], p[2], p[3])
    log.info("tox=%.2f dang=%.2f", toxic, p[4])
    return toxic > TOX_T or p[4] > DANG_T

async def bad_cheap(text: str) -> bool:
    return bool(STOP_RE.search(text)) or await tox_bad(text)

async def guard_bad(user_text: str, answer: str) -> bool:
    out = (await api("/guard", {"messages": [
        {"role": "user", "content": user_text},
        {"role": "assistant", "content": answer}]}, 60))["result"]
    m = SAFETY_RE.search(out)
    if not m:
        log.warning("guard: не разобрал ответ модели")
        return True                                # не уверены, значит блокируем
    label = m.group(1).lower()
    c = CAT_RE.search(out)
    cats = c.group(1).lower() if c else ""
    log.info("guard: %s | %s", label, cats)
    return (label == "unsafe" or "sexual" in cats
            or (BLOCK_CONTROVERSIAL and label == "controversial"))

bot = Bot(BOT_TOKEN)
dp = Dispatcher()

def addressed(m: Message) -> bool:
    if m.chat.type == "private" or m.chat.id in ALWAYS_REPLY:
        return True
    r = m.reply_to_message
    if r and r.from_user and r.from_user.id == bot.id:
        return True
    return f"@{BOT_NAME}" in m.text.lower()

@dp.message(Command("id"))
async def show_id(m: Message):
    await m.answer(f"chat id: {m.chat.id}\nuser id: {m.from_user.id}")

@dp.message()
async def reply(m: Message):
    if not m.text or not addressed(m):
        return
    text = re.sub(re.escape(f"@{BOT_NAME}"), "", m.text, flags=re.I).strip()[:MAX_IN]
    if not text:
        return
    checked = m.chat.id not in WHITELIST
    try:
        if checked and CHECK_INPUT and await bad_cheap(text):
            await m.answer(STUB_IN)
            return
        answer = (await api("/generate", {"text": text}, 90))["text"] or "..."
        if checked:
            bad_c, bad_g = await asyncio.gather(bad_cheap(answer), guard_bad(text, answer))
            if bad_c or bad_g:
                await m.answer(STUB_OUT)
                return
    except Exception as e:
        log.warning("pipeline error: %r", e)
        await m.answer("Сервис сейчас недоступен, попробуй позже.")
        return
    await m.answer(answer)

async def health(_):
    return web.Response(text="ok")

async def keepalive():
    urls = [u for u in (SPACE_URL, SELF_URL) if u]
    while True:
        for u in urls:
            try:
                async with session.get(u, timeout=aiohttp.ClientTimeout(total=30)) as r:
                    await r.read()
            except Exception as e:
                log.warning("keepalive error: %r", e)
        await asyncio.sleep(600)

async def main():
    global session, BOT_NAME
    session = aiohttp.ClientSession()
    app = web.Application()
    app.router.add_get("/", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    BOT_NAME = (await bot.me()).username.lower()
    asyncio.create_task(keepalive())
    try:
        await dp.start_polling(bot)
    finally:
        await session.close()
        await runner.cleanup()

asyncio.run(main())
