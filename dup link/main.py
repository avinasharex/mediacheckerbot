import os
import logging
import re
import asyncio
from datetime import datetime, timedelta
from telegram import Update, ChatMember, BotCommand
from telegram.ext import (
    Application, CommandHandler, MessageHandler, 
    filters, ContextTypes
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
                last_activity DATETIME,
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
async def auto_delete_message(message, delay: int = 2):
    await asyncio.sleep(delay)
    try:
        await message.delete()
    except Exception:
        pass

async def is_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    user_id = update.effective_user.id
    chat_id = update.effective_chat.id
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        return member.status in [ChatMember.ADMINISTRATOR, ChatMember.OWNER]
    except Exception:
        return False

async def update_user_activity(chat_id: int, user_id: int, username: str):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute('''
            INSERT INTO users (chat_id, user_id, username, last_activity)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET
                last_activity = excluded.last_activity,
                username = excluded.username
        ''', (chat_id, user_id, username, datetime.now()))
        await db.commit()

# ========== COMMANDS ==========
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 **Bot is ready!**\n\n"
        "• Add me as **Admin** in your group for full features.\n"
        "• Type `/help` to see all available commands.",
        parse_mode="Markdown"
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    help_text = (
        "🤖 **All Bot Commands**\n\n"
        "📌 **General & Stats:**\n"
        "• `/start` — Check if bot is active\n"
        "• `/help` — Show this command list\n"
        "• `/stats` — Total media statistics\n"
        "• `/weekstats` — Media stats for last 7 days\n"
        "• `/monthstats` — Media stats for last 30 days\n\n"
        "👮‍♂️ **Admin Commands:**\n"
        "• `/dupmed` — Toggle duplicate media removal (ON/OFF)\n"
        "• `/duplink` — Toggle duplicate link removal (ON/OFF)\n"
        "• `/alldup` — Toggle both media & link duplicate removal\n"
        "• `/inac <days>` — List users inactive for X days\n"
        "• `/inac warn <days>` — Mention & warn inactive users\n"
        "• `/inac ban <days>` — Remove inactive users from group"
    )
    await update.message.reply_text(help_text, parse_mode="Markdown")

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
            "• `/inac <days>` — List inactive users\n"
            "• `/inac warn <days>` — Warn inactive users\n"
            "• `/inac ban <days>` — Remove inactive users",
            parse_mode="Markdown"
        )
        return
    
    action = "list"
    try:
        if context.args[0].lower() in ["warn", "ban"]:
            action = context.args[0].lower()
            if len(context.args) < 2:
                await update.message.reply_text(f"Usage: `/inac {action} <days>`", parse_mode="Markdown")
                return
            days = int(context.args[1])
        else:
            days = int(context.args[0])
    except ValueError:
        await update.message.reply_text("Please provide a valid number of days.")
        return
    
    chat_id = update.effective_chat.id
    cutoff = datetime.now() - timedelta(days=days)
    
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute(
            "SELECT user_id, username, last_activity FROM users WHERE chat_id = ? AND last_activity < ?",
            (chat_id, cutoff)
        ) as cursor:
            rows = await cursor.fetchall()
    
    if not rows:
        await update.message.reply_text(f"No users inactive for {days}+ days.")
        return

    # 1. LIST MODE
    if action == "list":
        text = f"👻 Users inactive for {days}+ days:\n\n"
        for user_id, username, last in rows[:50]:
            name = f"@{username}" if username else f"ID:{user_id}"
            text += f"• {name}\n"
        await update.message.reply_text(text)

    # 2. WARN MODE
    elif action == "warn":
        mentions = []
        for user_id, username, _ in rows[:50]:
            if username:
                mentions.append(f"@{username}")
            else:
                mentions.append(f'<a href="tg://user?id={user_id}">User ({user_id})</a>')
        
        mention_text = " ".join(mentions)
        warn_text = (
            f"⚠️ <b>Inactivity Warning!</b>\n\n"
            f"The following users have been inactive for <b>{days}+ days</b>:\n"
            f"{mention_text}\n\n"
            f"Please stay active in the group to avoid removal!"
        )
        await update.message.reply_text(warn_text, parse_mode="HTML")

    # 3. BAN (REMOVE) MODE
    elif action == "ban":
        removed_count = 0
        failed_count = 0
        
        status_msg = await update.message.reply_text(f"⏳ Removing users inactive for {days}+ days...")
        
        async with aiosqlite.connect(DB_NAME) as db:
            for user_id, username, _ in rows:
                try:
                    member = await context.bot.get_chat_member(chat_id, user_id)
                    if member.status in [ChatMember.ADMINISTRATOR, ChatMember.OWNER]:
                        continue
                    
                    await context.bot.ban_chat_member(chat_id, user_id)
                    await context.bot.unban_chat_member(chat_id, user_id)
                    
                    await db.execute("DELETE FROM users WHERE chat_id = ? AND user_id = ?", (chat_id, user_id))
                    removed_count += 1
                    await asyncio.sleep(0.3)
                except Exception as e:
                    logger.error(f"Failed to remove {user_id}: {e}")
                    failed_count += 1
            await db.commit()
        
        await status_msg.edit_text(
            f"✅ <b>Cleanup Complete!</b>\n\n"
            f"• Removed: <b>{removed_count}</b> users\n"
            f"• Failed/Skipped: <b>{failed_count}</b> users",
            parse_mode="HTML"
        )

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

# ========== MEDIA & LINK HANDLER ==========
async def handle_media(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.message
    if not message or not message.chat or not message.from_user:
        return
    
    chat_id = message.chat.id
    user = message.from_user
    await update_user_activity(chat_id, user.id, user.username)
    
    # Check settings
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT dup_media, dup_link FROM settings WHERE chat_id = ?", (chat_id,)) as cursor:
            row = await cursor.fetchone()
            dup_media = row[0] if row else 1
            dup_link = row[1] if row else 1
    
    # Handle media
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
                        warn_msg = await context.bot.send_message(
                            chat_id,
                            f"⚠️ Duplicate {media_type} removed"
                        )
                        asyncio.create_task(auto_delete_message(warn_msg, 2))
                    except Exception:
                        pass
                    return
        else:
            async with aiosqlite.connect(DB_NAME) as db:
                await db.execute('''
                    INSERT OR IGNORE INTO media (chat_id, file_unique_id, file_id, media_type, user_id, username, message_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                ''', (chat_id, file_unique_id, file_id, media_type, user.id, user.username, message.message_id))
                await db.commit()
    
    # Handle links
    if message.text or message.caption:
        text = message.text or message.caption or ""
        urls = re.findall(r'https?://\S+', text)
        
        for url in urls:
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
                            warn_msg = await context.bot.send_message(
                                chat_id, 
                                "⚠️ Duplicate link removed"
                            )
                            asyncio.create_task(auto_delete_message(warn_msg, 2))
                        except Exception:
                            pass
                        return

# ========== MAIN ==========
async def post_init(app: Application):
    await init_db()
    
    # Register command menu for '/' autocomplete in Telegram
    commands = [
        BotCommand("start", "Start the bot"),
        BotCommand("help", "Show all commands list"),
        BotCommand("stats", "Total media statistics"),
        BotCommand("weekstats", "Last 7 days media stats"),
        BotCommand("monthstats", "Last 30 days media stats"),
        BotCommand("inac", "Check, warn, or ban inactive users (Admin)"),
        BotCommand("dupmed", "Toggle duplicate media removal (Admin)"),
        BotCommand("duplink", "Toggle duplicate link removal (Admin)"),
        BotCommand("alldup", "Toggle both media & link removal (Admin)"),
    ]
    await app.bot.set_my_commands(commands)

def main():
    app = Application.builder().token(TOKEN).post_init(post_init).build()
    
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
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
    
    print("Bot started...")
    app.run_polling()

if __name__ == "__main__":
    main()