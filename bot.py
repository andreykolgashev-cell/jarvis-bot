import os
import asyncio
import telebot
import whisper
import requests
import sqlite3
from datetime import datetime
from config import DEEPSEEK_API_KEY, TELEGRAM_BOT_TOKEN, WHISPER_MODEL
from edge_tts import Communicate
import subprocess

os.chdir(os.path.dirname(os.path.abspath(__file__)))

async def speak_edge(text, filename="reply.mp3"):
    communicate = Communicate(text, "ru-RU-MikhailNeural")
    await communicate.save(filename)

bot = telebot.TeleBot(TELEGRAM_BOT_TOKEN)
whisper_model = whisper.load_model(WHISPER_MODEL, device="cpu")

conn = sqlite3.connect('jarvis_memory.db', check_same_thread=False)
cursor = conn.cursor()
cursor.execute('''CREATE TABLE IF NOT EXISTS conversations 
                  (id INTEGER PRIMARY KEY AUTOINCREMENT,
                   user_id TEXT,
                   role TEXT,
                   message TEXT,
                   timestamp DATETIME)''')
conn.commit()

def save_to_memory(user_id, role, message):
    cursor.execute("INSERT INTO conversations (user_id, role, message, timestamp) VALUES (?, ?, ?, ?)",
                   (user_id, role, message, datetime.now()))
    conn.commit()

def get_conversation_history(user_id, limit=10):
    cursor.execute("SELECT role, message FROM conversations WHERE user_id = ? ORDER BY timestamp DESC LIMIT ?",
                   (user_id, limit))
    rows = cursor.fetchall()
    history = []
    for role, msg in reversed(rows):
        history.append({"role": role, "content": msg})
    return history

def ask_deepseek(user_id, prompt):
    save_to_memory(user_id, "user", prompt)
    history = get_conversation_history(user_id)

    headers = {
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "http://localhost",
        "X-Title": "Jarvis"
    }

    payload = {
        "model": "deepseek/deepseek-chat",
        "messages": history,
        "stream": False
    }

    try:
        response = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=30
        )
        result = response.json()
        reply = result['choices'][0]['message']['content']
        save_to_memory(user_id, "assistant", reply)
        return reply
    except Exception as e:
        return f"Ошибка связи с OpenRouter: {str(e)}"

def mp3_to_video_note(mp3_file, output_file="video_note.mp4"):
    cmd = [
        "ffmpeg", "-y",
        "-i", mp3_file,
        "-filter_complex", "color=c=black:s=240x240:r=1,format=yuv420p[a];[0:a]anull[b]",
        "-map", "[a]", "-map", "[b]",
        "-c:v", "libx264", "-tune", "stillimage",
        "-c:a", "aac", "-b:a", "32k",
        "-shortest",
        output_file
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return output_file

@bot.message_handler(content_types=['voice'])
def handle_voice(message):
    try:
        file_info = bot.get_file(message.voice.file_id)
        downloaded_file = bot.download_file(file_info.file_path)

        with open("voice.ogg", "wb") as f:
            f.write(downloaded_file)

        result = whisper_model.transcribe("voice.ogg", language="ru", task="transcribe")
        user_text = result["text"]

        bot.reply_to(message, f"🎤 Ты сказал: {user_text}")

        reply = ask_deepseek(str(message.from_user.id), user_text)

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(speak_edge(reply, "reply.mp3"))
        loop.close()

        video_note = mp3_to_video_note("reply.mp3", "video_note.mp4")

        if os.path.exists(video_note) and os.path.getsize(video_note) > 10000:
            with open(video_note, "rb") as f:
                bot.send_video_note(message.chat.id, f, reply_to_message_id=message.message_id)
        else:
            bot.reply_to(message, reply)

        os.remove("voice.ogg")
        os.remove("reply.mp3")
        if os.path.exists(video_note):
            os.remove(video_note)

    except Exception as e:
        bot.reply_to(message, f"❌ Ошибка: {str(e)}")

@bot.message_handler(func=lambda message: True)
def handle_text(message):
    reply = ask_deepseek(str(message.from_user.id), message.text)
    bot.reply_to(message, reply)

if __name__ == "__main__":
    print("🤖 Джарвис запущен. Жду голосовых команд...")
    bot.infinity_polling()
