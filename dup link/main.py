import os
import logging
import re
from datetime import datetime, timedelta
from telegram import Update, ChatMember
from telegram.ext import (
    Application, CommandHandler, MessageHandler, 
    ChatMemberHandler, filters, ContextTypes
)
from dotenv import load_dotenv
import aiosqlite

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")
DB_NAME = "bot_data.db"

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ========== DATABASE SETUP ==========
async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS media (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER,
                file_unique_id TEXT,
                file_id TEXT,
                media_type TEXT,
                user_id INTEGER,
                username TEXT,
                message_id INTEGER,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(chat_id, file_unique_id)
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS links (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER,
                url TEXT,
                user_id INTEGER,
                username TEXT,
                message_id INTEGER,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(chat_id, url)
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS users (
                chat_id INTEGER,
                user_id INTEGER,
                username TEXT,
                full_name TEXT,
                last_media DATETIME,
                joined_date DATETIME DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (chat_id, user_id)
            )
        ''')
        await db.execute('''
            CREATE TABLE IF NOT EXISTS settings (
                chat_id INTEGER PRIMARY KEY,
                dup_media INTEGER DEFAULT 1,
                dup_link INTEGER DEFAULT 1,
                daily_stats INTEGER DEFAULT 0
            )
        ''')
        await db.commit()

# ========== HELPER FUNCTIONS ==========
async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    member = await context.bot.get_chat_member(chat_id, user_id)
    return member.status in [ChatMember.ADMINISTRATOR, ChatMember.OWNER]

async def update_member(chat_id: int, user):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute('''
            INSERT INTO users (chat_id, user_id, username, full_name, last_media)
            VALUES (?, ?, ?, ?, NULL)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET
                username = excluded.username,
                full_name = excluded.full_name
        ''', (chat_id, user.id, user.username, user.full_name))
        await db.commit()

async def update_last_media(chat_id: int, user_id: int):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute('''
            UPDATE users SET last_media = ? 
            WHERE chat_id = ? AND user_id = ?
        ''', (datetime.now(), chat_id, user_id))
        await db.commit()

# ========== COMMANDS ==========
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 Bot is ready!\n\n"
        "Commands:\n"
        "/stats /weekstats /monthstats\n"
        "/dupmed /duplink /alldup\n"
        "/inac <days>\n"
        "/inac warn <days>\n"
        "/inac ban <days>"
    )

async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT media_type, COUNT(*) FROM media WHERE chat_id = ? GROUP BY media_type",
            (chat_id,)
        ) as cursor:
            rows = await cursor.fetchall()
    
    if not rows:
        await update.message.reply_text("No media stats yet.")
        return
    
    text = "📊 **Media Statistics**\n\n"
    total = 0
    for media_type, count in rows:
        text += f"• {media_type}: {count}\n"
        total += count
    text += f"\n**Total:** {total}"
    await update.message.reply_text(text, parse_mode="Markdown")

async def weekstats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    week_ago = datetime.now() - timedelta(days=7)
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT media_type, COUNT(*) FROM media WHERE chat_id = ? AND timestamp >= ? GROUP BY media_type",
            (chat_id, week_ago)
        ) as cursor:
            rows = await cursor.fetchall()
    
    text = "📊 **Weekly Media Stats**\n\n"
    if not rows:
        text += "No media this week."
    else:
        for media_type, count in rows:
            text += f"• {media_type}: {count}\n"
    await update.message.reply_text(text, parse_mode="Markdown")

async def monthstats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    month_ago = datetime.now() - timedelta(days=30)
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT media_type, COUNT(*) FROM media WHERE chat_id = ? AND timestamp >= ? GROUP BY media_type",
            (chat_id, month_ago)
        ) as cursor:
            rows = await cursor.fetchall()
    
    text = "📊 **Monthly Media Stats**\n\n"
    if not rows:
        text += "No media this month."
    else:
        for media_type, count in rows:
            text += f"• {media_type}: {count}\n"
    await update.message.reply_text(text, parse_mode="Markdown")

async def inac(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        await update.message.reply_text("Admin only command.")
        return

    if not context.args:
        await update.message.reply_text(
            "Usage:\n"
            "/inac <days> → List inactive users\n"
            "/inac warn <days> → Warn inactive users\n"
            "/inac ban <days> → Ban inactive users"
        )
        return

    chat_id = update.effective_chat.id
    action = "list"
    days = None

    if context.args[0].lower() in ["warn", "ban"]:
        action = context.args[0].lower()
        if len(context.args) < 2:
            await update.message.reply_text(f"Usage: /inac {action} <days>")
            return
        try:
            days = int(context.args[1])
        except:
            await update.message.reply_text("Please give valid number of days.")
            return
    else:
        try:
            days = int(context.args[0])
        except:
            await update.message.reply_text("Please give valid number of days.")
            return

    cutoff = datetime.now() - timedelta(days=days)

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute('''
            SELECT user_id, username, full_name, joined_date 
            FROM users 
            WHERE chat_id = ? 
            AND joined_date < ?
            AND last_media IS NULL
        ''', (chat_id, cutoff)) as cursor:
            rows = await cursor.fetchall()

    if not rows:
        await update.message.reply_text(f"No users found who joined {days}+ days ago and never shared media/links.")
        return

    if action == "list":
        text = f"👻 Users who joined {days}+ days ago & never shared media/links:\n\n"
        for user_id, username, full_name, joined_date in rows[:60]:
            name = f"@{username}" if username else (full_name or f"ID:{user_id}")
            text += f"• {name} | Joined: {joined_date}\n"
        await update.message.reply_text(text)
        return

    if action == "warn":
        count = len(rows)
        warning_msg = (
            f"**INACTIVITY WARNING** ⚠️\n\n"
            f"You joined this group **{days}+ days** ago and haven't shared any photos, videos, documents or links yet.\n\n"
            f"To stay active in this community, please share relevant content.\n\n"
            f"Continued inactivity may result in removal from the group.\n\n"
            f"📝 Total warned users: **{count}**\n"
            f"✅ Warning sent to users who never shared media/links."
        )
        await update.message.reply_text(warning_msg, parse_mode="Markdown")
        return

    # Ban action
    success = 0
    failed = 0

    for user_id, username, full_name, joined_date in rows:
        try:
            await context.bot.ban_chat_member(chat_id, user_id)
            await context.bot.unban_chat_member(chat_id, user_id)
            success += 1
        except Exception as e:
            failed += 1
            logger.error(f"Ban failed for {user_id}: {e}")

    await update.message.reply_text(f"✅ Ban completed\nSuccess: {success}\nFailed: {failed}")

async def toggle_dup(update: Update, context: ContextTypes.DEFAULT_TYPE, field: str):
    if not await is_admin(update, context):
        await update.message.reply_text("Admin only.")
        return
    
    chat_id = update.effective_chat.id
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute(f'''
            INSERT INTO settings (chat_id, {field}) VALUES (?, 1)
            ON CONFLICT(chat_id) DO UPDATE SET {field} = 1 - {field}
        ''', (chat_id,))
        await db.commit()
        
        async with db.execute(f"SELECT {field} FROM settings WHERE chat_id = ?", (chat_id,)) as cursor:
            row = await cursor.fetchone()
            status = "ON ✅" if row[0] else "OFF ❌"
    
    await update.message.reply_text(f"{field} is now {status}")

async def dupmed(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await toggle_dup(update, context, "dup_media")

async def duplink(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await toggle_dup(update, context, "dup_link")

async def alldup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await is_admin(update, context):
        return
    await toggle_dup(update, context, "dup_media")
    await toggle_dup(update, context, "dup_link")

# ========== MEDIA HANDLER ==========
async def handle_media(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if not message or not message.chat:
        return
    
    chat_id = message.chat.id
    user = message.from_user

    await update_member(chat_id, user)

    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT dup_media, dup_link FROM settings WHERE chat_id = ?", (chat_id,)) as cursor:
            row = await cursor.fetchone()
            dup_media = row[0] if row else 1
            dup_link = row[1] if row else 1

    media = None
    media_type = None

    if message.photo:
        media = message.photo[-1]
        media_type = "photo"
    elif message.video:
        media = message.video
        media_type = "video"
    elif message.document:
        media = message.document
        media_type = "document"
    elif message.animation:
        media = message.animation
        media_type = "animation"
    elif message.audio:
        media = message.audio
        media_type = "audio"
    elif message.voice:
        media = message.voice
        media_type = "voice"

    if media:
        await update_last_media(chat_id, user.id)
        file_unique_id = media.file_unique_id
        file_id = media.file_id

        if dup_media:
            async with aiosqlite.connect(DB_NAME) as db:
                try:
                    await db.execute('''
                        INSERT INTO media (chat_id, file_unique_id, file_id, media_type, user_id, username, message_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                    ''', (chat_id, file_unique_id, file_id, media_type, user.id, user.username, message.message_id))
                    await db.commit()
                except aiosqlite.IntegrityError:
                    try:
                        await message.delete()
                        await context.bot.send_message(chat_id, f"⚠️ Duplicate {media_type} removed")
                    except:
                        pass
                    return
        else:
            async with aiosqlite.connect(DB_NAME) as db:
                await db.execute('''
                    INSERT OR IGNORE INTO media (chat_id, file_unique_id, file_id, media_type, user_id, username, message_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                ''', (chat_id, file_unique_id, file_id, media_type, user.id, user.username, message.message_id))
                await db.commit()

    # Links handling
    if message.text or message.caption:
        text = message.text or message.caption or ""
        urls = re.findall(r'https?://\S+', text)
        
        for url in urls:
            await update_last_media(chat_id, user.id)  # link bhejne pe bhi active maano
            if dup_link:
                async with aiosqlite.connect(DB_NAME) as db:
                    try:
                        await db.execute('''
                            INSERT INTO links (chat_id, url, user_id, username, message_id)
                            VALUES (?, ?, ?, ?, ?)
                        ''', (chat_id, url, user.id, user.username, message.message_id))
                        await db.commit()
                    except aiosqlite.IntegrityError:
                        try:
                            await message.delete()
                            await context.bot.send_message(chat_id, "⚠️ Duplicate link removed")
                        except:
                            pass
                        return

# ========== CHAT MEMBER HANDLER ==========
async def chat_member_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    result = update.chat_member
    if not result:
        return

    chat_id = result.chat.id
    user = result.new_chat_member.user
    status = result.new_chat_member.status

    if status in ["member", "administrator", "creator"]:
        await update_member(chat_id, user)
    elif status in ["left", "kicked"]:
        async with aiosqlite.connect(DB_NAME) as db:
            await db.execute(
                "DELETE FROM users WHERE chat_id = ? AND user_id = ?",
                (chat_id, user.id)
            )
            await db.commit()

# ========== MAIN ==========
async def post_init(app: Application):
    await init_db()

def main():
    app = Application.builder().token(TOKEN).post_init(post_init).build()
    
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler("weekstats", weekstats))
    app.add_handler(CommandHandler("monthstats", monthstats))
    app.add_handler(CommandHandler("inac", inac))
    app.add_handler(CommandHandler("dupmed", dupmed))
    app.add_handler(CommandHandler("duplink", duplink))
    app.add_handler(CommandHandler("alldup", alldup))
    
    app.add_handler(MessageHandler(
        filters.PHOTO | filters.VIDEO | filters.Document.ALL | 
        filters.ANIMATION | filters.AUDIO | filters.VOICE | filters.TEXT,
        handle_media
    ))
    
    app.add_handler(ChatMemberHandler(chat_member_handler, ChatMemberHandler.CHAT_MEMBER))
    
    print("Bot started...")
    app.run_polling(allowed_updates=["message", "chat_member", "my_chat_member"])

if __name__ == "__main__":
    main()