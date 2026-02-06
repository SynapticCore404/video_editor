import asyncio
import os
import re
import shlex
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatAction
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, FSInputFile, InlineKeyboardButton,
                           InlineKeyboardMarkup, Message)
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN", "")
router = Router()


class AddMusicStates(StatesGroup):
    waiting_audio = State()
    waiting_time = State()


class TrimStates(StatesGroup):
    waiting_time = State()


@dataclass
class VideoSession:
    video_file_id: str
    action: Optional[str] = None
    audio_file_id: Optional[str] = None
    start_sec: Optional[float] = None
    end_sec: Optional[float] = None


def parse_timecode(text: str) -> Optional[Tuple[float, float]]:
    s = text.strip().replace(",", " ")
    parts = [p for p in s.split() if p]
    if len(parts) < 2:
        return None
    def to_seconds(tok: str) -> Optional[float]:
        if re.fullmatch(r"\d+(?:\.\d+)?", tok):
            return float(tok)
        if re.fullmatch(r"\d+:\d+(?::\d+(?:\.\d+)?)?", tok):
            segs = tok.split(":")
            segs = [float(x) for x in segs]
            if len(segs) == 2:
                return segs[0] * 60 + segs[1]
            if len(segs) == 3:
                return segs[0] * 3600 + segs[1] * 60 + segs[2]
        return None
    a = to_seconds(parts[0])
    b = to_seconds(parts[1])
    if a is None or b is None:
        return None
    if b <= a:
        return None
    return (a, b)


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


async def safe_delete_message(message: Message) -> None:
    try:
        await message.delete()
    except Exception:
        pass


async def safe_delete_by_id(bot: Bot, chat_id: int, message_id: int) -> None:
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        pass


def ffprobe_duration(path: Path) -> Optional[float]:
    try:
        out = subprocess.check_output([
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path)
        ], stderr=subprocess.STDOUT)
        return float(out.decode().strip())
    except Exception:
        return None


def ffprobe_has_audio(path: Path) -> bool:
    try:
        out = subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
            "stream=index", "-of", "csv=p=0", str(path)
        ], stderr=subprocess.STDOUT)
        return bool(out.decode().strip())
    except Exception:
        return False


async def download_file(bot: Bot, file_id: str, dest: Path) -> None:
    f = await bot.get_file(file_id)
    await bot.download(file=f, destination=dest)


def keyboard_for_options() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Ovozini o'chirish", callback_data="mute")],
        [InlineKeyboardButton(text="Musiqa qo'shish", callback_data="add_music")],
        [InlineKeyboardButton(text="Video Note", callback_data="video_note")],
        [InlineKeyboardButton(text="trim", callback_data="trim")],
    ])


@router.message(CommandStart())
async def start_cmd(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Salom! Menga video yuboring. Keyin kerakli amalni tanlang:")


@router.message(F.video)
async def handle_video(message: Message, state: FSMContext):
    await state.clear()
    data = await state.get_data()
    await state.update_data(session=VideoSession(video_file_id=message.video.file_id).__dict__)
    await message.answer("Amalni tanlang:", reply_markup=keyboard_for_options())


@router.callback_query(F.data == "mute")
async def on_mute(cb: CallbackQuery, state: FSMContext, bot: Bot):
    await cb.answer()
    await safe_delete_message(cb.message)
    d = await state.get_data()
    s = d.get("session")
    if not s or not s.get("video_file_id"):
        await cb.message.answer("Avval video yuboring.")
        return
    processing = await bot.send_message(cb.message.chat.id, "Jarayonda...")
    with tempfile.TemporaryDirectory(prefix="ve_") as td:
        in_path = Path(td) / "in.mp4"
        out_path = Path(td) / "out.mp4"
        await download_file(bot, s["video_file_id"], in_path)
        cmd = ["ffmpeg", "-y", "-i", str(in_path), "-c:v", "copy", "-an", str(out_path)]
        try:
            await bot.send_chat_action(cb.message.chat.id, ChatAction.UPLOAD_VIDEO)
        except Exception:
            pass
        try:
            await asyncio.to_thread(run, cmd)
            await bot.send_video(cb.message.chat.id, FSInputFile(out_path))
        except Exception:
            await bot.send_message(cb.message.chat.id, "Xatolik yuz berdi. ffmpeg o'rnatilganligini tekshiring.")
        finally:
            await safe_delete_by_id(bot, cb.message.chat.id, processing.message_id)


@router.callback_query(F.data == "video_note")
async def on_video_note(cb: CallbackQuery, state: FSMContext, bot: Bot):
    await cb.answer()
    await safe_delete_message(cb.message)
    d = await state.get_data()
    s = d.get("session")
    if not s or not s.get("video_file_id"):
        await cb.message.answer("Avval video yuboring.")
        return
    processing = await bot.send_message(cb.message.chat.id, "Jarayonda...")
    with tempfile.TemporaryDirectory(prefix="ve_") as td:
        in_path = Path(td) / "in.mp4"
        out_path = Path(td) / "out.mp4"
        await download_file(bot, s["video_file_id"], in_path)
        vdur = ffprobe_duration(in_path) or 0.0
        max_len = 59 if vdur <= 0 else int(min(59, vdur))
        vf = "crop='min(iw,ih)':'min(iw,ih)',scale=256:256"
        cmd = [
            "ffmpeg", "-y", "-i", str(in_path),
            "-vf", vf,
            "-t", str(max_len),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            "-c:a", "aac", "-b:a", "128k",
            str(out_path)
        ]
        try:
            await bot.send_chat_action(cb.message.chat.id, ChatAction.UPLOAD_VIDEO_NOTE)
        except Exception:
            pass
        try:
            await asyncio.to_thread(run, cmd)
            await bot.send_video_note(cb.message.chat.id, FSInputFile(out_path), length=256)
        except Exception:
            await bot.send_message(cb.message.chat.id, "Xatolik yuz berdi. ffmpeg o'rnatilganligini tekshiring.")
        finally:
            await safe_delete_by_id(bot, cb.message.chat.id, processing.message_id)


@router.callback_query(F.data == "add_music")
async def on_add_music(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await safe_delete_message(cb.message)
    d = await state.get_data()
    s = d.get("session")
    if not s or not s.get("video_file_id"):
        await cb.message.answer("Avval video yuboring.")
        return
    s["action"] = "add_music"
    await state.update_data(session=s)
    await state.set_state(AddMusicStates.waiting_audio)
    await cb.message.answer("Musiqa faylini yuboring (audio/voice mp3/ogg va h.k.).")


@router.message(AddMusicStates.waiting_audio, F.audio | F.voice | F.document)
async def on_music_received(message: Message, state: FSMContext):
    file_id = None
    if message.audio:
        file_id = message.audio.file_id
    elif message.voice:
        file_id = message.voice.file_id
    elif message.document and (message.document.mime_type or "").startswith("audio"):
        file_id = message.document.file_id
    if not file_id:
        await message.answer("Yuborilgan fayl audio emas. Iltimos, audio yuboring.")
        return
    d = await state.get_data()
    s = d.get("session") or {}
    s["audio_file_id"] = file_id
    await state.update_data(session=s)
    await state.set_state(AddMusicStates.waiting_time)
    await message.answer("Qaysi vaqt oralig'iga qo'shamiz? Masalan: 0:10 0:40")


@router.message(AddMusicStates.waiting_time, F.text)
async def on_time_received(message: Message, state: FSMContext, bot: Bot):
    rng = parse_timecode(message.text)
    if not rng:
        await message.answer("Noto'g'ri format. Masalan: 0:10 0:40")
        return
    start_s, end_s = rng
    d = await state.get_data()
    s = d.get("session") or {}
    if not s.get("video_file_id") or not s.get("audio_file_id"):
        await message.answer("Sessiya topilmadi. Iltimos, qaytadan urinib ko'ring.")
        await state.clear()
        return
    s["start_sec"] = start_s
    s["end_sec"] = end_s
    await state.update_data(session=s)
    processing = await bot.send_message(message.chat.id, "Jarayonda...")
    with tempfile.TemporaryDirectory(prefix="ve_") as td:
        v_in = Path(td) / "in.mp4"
        a_in = Path(td) / "in_audio"
        out_path = Path(td) / "out.mp4"
        await download_file(bot, s["video_file_id"], v_in)
        await download_file(bot, s["audio_file_id"], a_in)
        vdur = ffprobe_duration(v_in) or 0.0
        if start_s >= vdur:
            await message.answer("Boshlanish vaqti video davomiyligidan katta.")
            await state.clear()
            return
        end_s = min(end_s, vdur)
        delay_ms = int(max(0.0, start_s) * 1000)
        seg_len = max(0.0, end_s - start_s)
        has_aud = ffprobe_has_audio(v_in)
        try:
            await bot.send_chat_action(message.chat.id, ChatAction.UPLOAD_VIDEO)
        except Exception:
            pass
        try:
            if has_aud:
                fc = f"[1:a]atrim=0:{seg_len},asetpts=PTS-STARTPTS,volume=1.0[a1];" \
                     f"[a1]adelay=delays={delay_ms}:all=1[a1d];" \
                     f"[0:a][a1d]amix=inputs=2:duration=longest:dropout_transition=2[aout]"
                cmd = [
                    "ffmpeg", "-y", "-i", str(v_in), "-i", str(a_in),
                    "-filter_complex", fc,
                    "-map", "0:v", "-map", "[aout]",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    str(out_path)
                ]
            else:
                fc = f"[1:a]atrim=0:{seg_len},asetpts=PTS-STARTPTS,volume=1.0[a1];" \
                     f"[a1]adelay=delays={delay_ms}:all=1[a1d];" \
                     f"[2:a][a1d]amix=inputs=2:duration=longest:dropout_transition=2[aout]"
                cmd = [
                    "ffmpeg", "-y", "-i", str(v_in), "-i", str(a_in),
                    "-f", "lavfi", "-t", f"{vdur}", "-i", "anullsrc=r=48000:cl=stereo",
                    "-filter_complex", fc,
                    "-map", "0:v", "-map", "[aout]",
                    "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                    str(out_path)
                ]
            await asyncio.to_thread(run, cmd)
            await message.answer_video(FSInputFile(out_path))
        except Exception:
            await message.answer("Xatolik yuz berdi. ffmpeg o'rnatilganligini tekshiring.")
        finally:
            await safe_delete_by_id(bot, message.chat.id, processing.message_id)
    await state.clear()


@router.callback_query(F.data == "trim")
async def on_trim(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await safe_delete_message(cb.message)
    d = await state.get_data()
    s = d.get("session")
    if not s or not s.get("video_file_id"):
        await cb.message.answer("Avval video yuboring.")
        return
    s["action"] = "trim"
    await state.update_data(session=s)
    await state.set_state(TrimStates.waiting_time)
    await cb.message.answer("Qaysi vaqt oralig'ini kesamiz? Masalan: 0:10 0:30")


@router.message(TrimStates.waiting_time, F.text)
async def on_trim_time_received(message: Message, state: FSMContext, bot: Bot):
    rng = parse_timecode(message.text)
    if not rng:
        await message.answer("Noto'g'ri format. Masalan: 0:10 0:30")
        return
    start_s, end_s = rng
    d = await state.get_data()
    s = d.get("session") or {}
    if not s.get("video_file_id"):
        await message.answer("Sessiya topilmadi. Iltimos, qaytadan urinib ko'ring.")
        await state.clear()
        return
    processing = await bot.send_message(message.chat.id, "Jarayonda...")
    with tempfile.TemporaryDirectory(prefix="ve_") as td:
        v_in = Path(td) / "in.mp4"
        out_path = Path(td) / "out.mp4"
        await download_file(bot, s["video_file_id"], v_in)
        vdur = ffprobe_duration(v_in) or 0.0
        if start_s >= vdur:
            await message.answer("Boshlanish vaqti video davomiyligidan katta.")
            await state.clear()
            return
        end_s = min(end_s, vdur)
        seg_len = max(0.0, end_s - start_s)
        try:
            await bot.send_chat_action(message.chat.id, ChatAction.UPLOAD_VIDEO)
        except Exception:
            pass
        cmd = [
            "ffmpeg", "-y", "-ss", str(start_s), "-t", str(seg_len),
            "-i", str(v_in),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-c:a", "aac", "-b:a", "128k",
            str(out_path)
        ]
        try:
            await asyncio.to_thread(run, cmd)
            await message.answer_video(FSInputFile(out_path))
        except Exception:
            await message.answer("Xatolik yuz berdi. ffmpeg o'rnatilganligini tekshiring.")
        finally:
            await safe_delete_by_id(bot, message.chat.id, processing.message_id)
    await state.clear()


async def main() -> None:
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN topilmadi. .env faylida BOT_TOKEN ni o'rnating.")
    bot = Bot(TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
