from fastapi import FastAPI, File, UploadFile, Request, HTTPException, Form, BackgroundTasks
from fastapi.responses import JSONResponse
import subprocess
import uuid
import os
import time
from pathlib import Path
import hashlib
from fastapi.middleware.cors import CORSMiddleware 
import requests
import transcribe
import asyncio
import llm_service
from pydantic import BaseModel
import traceback
from datetime import datetime

app = FastAPI()

# Preload whisper model in background on startup to avoid blocking the server
@app.on_event("startup")
async def preload_whisper_model():
    print("[INFO] Scheduling Whisper model preload in background...")
    # Run the potentially-long blocking model load in a thread so the event loop
    # and server startup aren't blocked. Any exceptions will be printed.
    async def _bg_load():
        try:
            # Use 'large-v3-turbo' which is pre-downloaded in ./models/
            await asyncio.to_thread(transcribe.ensure_model_loaded, 'large-v3-turbo')
            print("[INFO] Whisper model preload finished")
        except Exception as e:
            print(f"[ERROR] Whisper preload failed: {e}")

    try:
        asyncio.create_task(_bg_load())
    except Exception as e:
        print(f"[WARN] Could not schedule Whisper model preload: {e}")

origins = [
    "http://localhost",
    "http://localhost:8000",
    "http://127.0.0.1:5500",
    "http://localhost:3000",
    "http://34.51.187.94",
    "http://34.51.187.94:8000",
    "*"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"]  
)

UPLOAD_DIR = Path("uploads/tmp")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# Use on-disk marker files (one file per processed hash) to make duplicate
# detection atomic and safe across processes/workers.
PROCESSED_MARKER_DIR = UPLOAD_DIR.parent / "processed_hashes"
PROCESSED_MARKER_DIR.mkdir(parents=True, exist_ok=True)
marker_count = len(list(PROCESSED_MARKER_DIR.iterdir())) if PROCESSED_MARKER_DIR.exists() else 0
print(f"[INFO] Server ishga tushdi. processed_marker_dir={PROCESSED_MARKER_DIR} ({marker_count} markers)")

# In-memory store for transcription tasks/results (wav_filename -> {status, text|error, progress info})
TRANSCRIPTIONS: dict = {}


def run_transcription_and_store(path: Path, wav_name: str, marker_path: str | None = None, model_name: str = 'large-v3-turbo'):
    """Background task: run transcription and store result in TRANSCRIPTIONS.

    Accepts `marker_path` (string) so it can remove the on-disk marker if the
    task is cancelled or fails — allowing retries.
    """
    start_time = time.time()
    TRANSCRIPTIONS[wav_name] = {
        "status": "processing",
        "stage": "loading_model",
        "stage_name": "Model yuklanmoqda",
        "progress": 10,
        "started_at": datetime.now().isoformat(),
        "elapsed_seconds": 0,
        "estimated_seconds": None
    }
    
    try:
        # Update stage: transcribing
        TRANSCRIPTIONS[wav_name].update({
            "stage": "transcribing",
            "stage_name": "Audio transkripsiya qilinmoqda",
            "progress": 30,
            "elapsed_seconds": int(time.time() - start_time)
        })
        
        text = transcribe.transcribe_whisper(path, model_name=model_name)
        
        elapsed = int(time.time() - start_time)
        TRANSCRIPTIONS[wav_name] = {
            "status": "done",
            "stage": "completed",
            "stage_name": "Tayyor",
            "text": text,
            "progress": 100,
            "started_at": TRANSCRIPTIONS[wav_name].get("started_at"),
            "completed_at": datetime.now().isoformat(),
            "elapsed_seconds": elapsed,
            "word_count": len(text.split()) if text else 0
        }
        print(f"[TRANSCRIBE] ✓ Finished transcription for {wav_name} in {elapsed}s")
    except asyncio.CancelledError:
        # Background task was cancelled (e.g. during shutdown). Remove marker
        # so the same file can be retried later and record cancelled status.
        TRANSCRIPTIONS[wav_name] = {
            "status": "cancelled",
            "stage": "cancelled",
            "stage_name": "Bekor qilindi",
            "progress": 0
        }
        print(f"[TRANSCRIBE] Cancelled transcription for {wav_name}")
        if marker_path:
            try:
                Path(marker_path).unlink(missing_ok=True)
                print(f"[CLEANUP] Removed marker due to cancellation: {marker_path}")
            except Exception:
                pass
        raise
    except Exception as e:
        elapsed = int(time.time() - start_time) if 'start_time' in dir() else 0
        TRANSCRIPTIONS[wav_name] = {
            "status": "error",
            "stage": "error",
            "stage_name": "Xatolik yuz berdi",
            "error": str(e),
            "progress": 0,
            "elapsed_seconds": elapsed
        }
        print(f"[TRANSCRIBE ERROR] {wav_name}: {e}")
        # If transcription failed, remove marker so the file may be retried.
        if marker_path:
            try:
                Path(marker_path).unlink(missing_ok=True)
                print(f"[CLEANUP] Removed marker due to transcription error: {marker_path}")
            except Exception:
                pass

@app.post("/upload/")
async def upload(request: Request, background_tasks: BackgroundTasks, file: UploadFile = File(...), force: bool = Form(False)): # `UploadFile` obyektidan foydalanamiz
    # Ensure `he` (HTTPException) is defined for use in `finally` cleanup checks
    he = None
    marker_count_current = len(list(PROCESSED_MARKER_DIR.iterdir())) if PROCESSED_MARKER_DIR.exists() else 0
    print(f"[INFO] Yangi yuklash so'rovi keldi. processed markers: {marker_count_current}")
    total_received = 0
    total_size = int(request.headers.get("content-length", 0)) # Bu Content-Length xizmat sarlavhasidan olinadi
    
    temp_input_filename = f"{uuid.uuid4()}_{file.filename}"
    temp_input_path = UPLOAD_DIR / temp_input_filename
    
    output_filename = f"{uuid.uuid4()}.wav"
    output_path = UPLOAD_DIR / output_filename

    SIZE_TOLERANCE_BYTES = 1024 
    
    file_hasher = hashlib.sha256() 
    # Initialize potentially-unbound variables so static analyzers
    # (and runtime exception paths) can't reference undefined locals.
    file_hash = None
    he = None
    marker_created = False
    marker_path = None

    try:
        # Fayl kontentini diskka yozish va progressni loglash
        # `file.read()` `UploadFile` obyektidan bo'laklab o'qiydi
        with open(temp_input_path, "wb") as buffer:
            while chunk := await file.read(1024 * 1024): # Faylni 1MB lik bo'laklarga bo'lib o'qish
                total_received += len(chunk)
                buffer.write(chunk)
                file_hasher.update(chunk) # Har bir bo'lakdan hash hisoblashda foydalanish
                percent = (total_received / total_size) * 100 if total_size else 0
                # Real vaqtda qabul qilish/diskka yozish progressi
                print(f"[INFO] Qabul qilinmoqda va diskka yozilmoqda: {total_received / 1024 / 1024:.2f} MB / {total_size / 1024 / 1024:.2f} MB ({percent:.2f}%)")

        # Fayl diskka to'liq yozilganini tasdiqlash logi
        print(f"[INFO] Fayl diskka to'liq yozildi: {temp_input_path.name}") 
        
        file_hash = file_hasher.hexdigest()

        # Use an on-disk marker file to ensure duplicate detection is atomic
        marker_path = PROCESSED_MARKER_DIR / file_hash
        lock_path = marker_path.with_suffix('.lock')
        try:
            # If a marker already exists, honor `force` to remove it and reprocess.
            if marker_path.exists():
                if force:
                    # Acquire a short-lived lock to avoid races when removing marker
                    try:
                        fd_lock = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                        os.close(fd_lock)
                        try:
                            if marker_path.exists():
                                os.remove(marker_path)
                                print(f"[INFO] Removed existing marker for {file_hash} due to force request")
                        finally:
                            try:
                                if os.path.exists(str(lock_path)):
                                    os.remove(str(lock_path))
                            except Exception:
                                pass
                    except FileExistsError:
                        # Someone else is operating on the marker right now
                        raise HTTPException(status_code=409, detail="Another process is handling this file; try again")
                    # Re-create the marker for this new processing run
                    fd = os.open(str(marker_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    os.close(fd)
                    marker_created = True
                    print(f"[INFO] Created marker for hash {file_hash} (forced)")
                else:
                    print(f"[INFO] Fayl takrorlandi: {file.filename} (Hash: {file_hash}). Qayta ishlov berilmaydi.")
                    raise HTTPException(
                        status_code=409,
                        detail=f"Bu fayl ({file.filename}) allaqachon qayta ishlangan. Hash: {file_hash}"
                    )
            else:
                fd = os.open(str(marker_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                marker_created = True
                print(f"[INFO] Created marker for hash {file_hash}")
        except FileExistsError:
            # Race: marker was created between exists() and os.open(); treat as duplicate
            print(f"[INFO] Fayl takrorlandi (race): {file.filename} (Hash: {file_hash}).")
            raise HTTPException(status_code=409, detail=f"Bu fayl ({file.filename}) allaqachon qayta ishlangan. Hash: {file_hash}")


        # Yuklash hajmi tekshiruvi
        if total_size > 0 and abs(total_received - total_size) > SIZE_TOLERANCE_BYTES:
            print(f"[ERROR] Yuklash hajmi mos kelmadi. Kutilgan: {total_size} bayt, Qabul qilingan: {total_received} bayt.")
            raise HTTPException(status_code=400, detail="Fayl to'liq yuklanmadi yoki hajmi mos kelmadi.")
        
        actual_written_size = temp_input_path.stat().st_size
        if total_size > 0 and abs(actual_written_size - total_size) > SIZE_TOLERANCE_BYTES:
            print(f"[ERROR] Diskka yozilgan fayl hajmi mos kelmadi. Kutilgan: {total_size} bayt, Yozilgan: {actual_written_size} bayt.")
            raise HTTPException(status_code=400, detail="Fayl to'liq yuklanmadi yoki diskka yozishda xato.")

        # Ensure the temp input file still exists before invoking ffmpeg
        print(f"[INFO] FFmpeg jarayoni boshlanmoqda... checking input file {temp_input_path}")
        if not temp_input_path.exists():
            print(f"[ERROR] Temp input file missing before ffmpeg: {temp_input_path}")
            raise HTTPException(status_code=500, detail=f"Temp input file missing: {temp_input_path}")

        try:
            process = subprocess.Popen(
            [
                "ffmpeg",
                "-loglevel", "error",
                "-analyzeduration", "100M",
                "-probesize", "100M",
                "-i", str(temp_input_path), # FFmpeg diskdagi faylni o'qiydi
                "-vn", "-ar", "16000", "-ac", "1", "-f", "wav",
                str(output_path)
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE
            )
        except FileNotFoundError as fnf:
            # ffmpeg executable not found or input file disappeared
            print(f"[ERROR] Failed to start ffmpeg or input missing: {fnf}")
            raise HTTPException(status_code=500, detail=f"FFmpeg start error or input missing: {fnf}")
        except Exception as ex:
            print(f"[ERROR] Unexpected error starting ffmpeg: {ex}")
            traceback.print_exc()
            raise HTTPException(status_code=500, detail=f"Unexpected error starting ffmpeg: {ex}")

        return_code = process.wait()
        stderr_output = process.stderr.read().decode(errors='ignore') if process.stderr else ""

        if return_code != 0:
            print(f"[FFMPEG ERROR - Exit Code {return_code}]:\n{stderr_output}")
            raise HTTPException(status_code=500, detail=f"FFmpeg xatosi (Exit Code {return_code}): {stderr_output.strip()}")

        if not output_path.exists() or output_path.stat().st_size < 1024 * 100:
            print(f"[FFMPEG OUTPUT WARNING]: Chiqish fayli mavjud emas yoki juda kichik.\n{stderr_output}")
            raise HTTPException(status_code=500, detail=f"Chiqish fayli mavjud emas yoki juda kichik. FFmpeg xatosi: {stderr_output.strip()}")

        # Bu tekshiruv fayl ishlanganidan keyin takrorlanmaydi, faqat kirishda tekshirish etarli.
        # Agar qandaydir sababga ko'ra bu yerga qayta kelsa, ehtiyot chorasi.
        # Bu yerda temp_input_path.exists() sharti ortiqcha, chunki fayl hozirgina ishlandi.
        # Asosiy tekshiruv fayl hashi to'plamda bor-yo'qligi bo'lishi kerak.
        # if file_hash in PROCESSED_FILE_HASHES and temp_input_path.exists(): # Hash allaqachon mavjud bo'lsa va fayl ham bo'lsa
        #     print(f"[INFO] Fayl takrorlandi (keyinroq aniqlandi): {file_hash}).")
        #     if output_path.exists():
        #         os.remove(output_path)
        #         print(f"[CLEANUP] Takrorlangan fayl bo'lganligi sababli WAV o'chirildi: {output_path.name}")
        #     raise HTTPException(
        #         status_code=409, 
        #         detail=f"Bu fayl allaqachon qayta ishlangan. Hash: {file_hash}"
        #     )
        
        print(f"[INFO] Fayl muvaffaqiyatli qayta ishlandi: {output_path.name}") 

        # Schedule transcription in background (so server responds quickly).
        # Record the marker path so the background task can remove it on
        # cancellation or error and allow retries.
        TRANSCRIPTIONS[output_path.name] = {"status": "processing", "marker_path": str(marker_path)}
        if background_tasks is not None:
            background_tasks.add_task(run_transcription_and_store, output_path, output_path.name, str(marker_path))

        return JSONResponse(content={
            "status": "success",
            "received_mb": round(total_received / 1024 / 1024, 2),
            "total_mb": round(total_size / 1024 / 1024, 2),
            "percentage": f"{(total_received / total_size) * 100:.2f}%" if total_size else "unknown",
            "output": str(output_path.name),
            "file_hash": file_hash,
            "transcription_status": TRANSCRIPTIONS[output_path.name]["status"]
        })

    except HTTPException as he:
        # If we created a marker but are aborting, remove it so retries can proceed.
        if marker_created and marker_path is not None and marker_path.exists():
            try:
                os.remove(marker_path)
                print(f"[CLEANUP] Removed marker for {file_hash} due to HTTPException")
            except Exception as _:
                pass
        raise he
    except Exception as e:
        print(f"[ERROR] Umumiy xato yuz berdi: {e}")
        # Cleanup marker on unexpected errors
        if marker_created and marker_path is not None and marker_path.exists():
            try:
                os.remove(marker_path)
                print(f"[CLEANUP] Removed marker for {file_hash} due to Exception")
            except Exception:
                pass
        raise HTTPException(status_code=500, detail=f"Serverda xato yuz berdi: {str(e)}")
    finally:
        if temp_input_path.exists():
            try:
                os.remove(temp_input_path)
                print(f"[CLEANUP] Deleted temporary input file: {temp_input_path.name}")
            except Exception as e:
                print(f"[CLEANUP ERROR] Could not delete temp input file {temp_input_path.name}: {e}")
        
        # Natijaviy WAV faylni faqatgina xato holatida tozalash
        # Bu qism faqat yuqoridagi 'try' blokidan HTTPException chiqsa ishga tushadi
        try:
            if output_path.exists() and he is not None and isinstance(he, HTTPException) and he.status_code != 200:
                try:
                    os.remove(output_path)
                    print(f"[CLEANUP] Xato tufayli natijaviy WAV fayl o'chirildi: {output_path.name}")
                except Exception as e:
                    print(f"[CLEANUP ERROR] Natijaviy WAV faylni o'chirishda xato: {output_path.name}: {e}")
        except Exception as cleanup_err:
            print(f"[CLEANUP ERROR] while checking/removing output file: {cleanup_err}")

@app.post("/upload_and_ask/")
async def upload_and_ask(wav_filename: str = Form(...), question: str = Form(...)):
    """
    Send a processed WAV file and a question to the external API.
    
    Args:
        wav_filename: The name of the processed WAV file to send
        question: The question to ask about the file
    """
    # Initialize potentially-unbound variable so static analysis
    # doesn't warn if an exception is raised before `files` is created.
    files = None

    try:
        # Check if the WAV file exists
        wav_path = UPLOAD_DIR / wav_filename
        if not wav_path.exists():
            raise HTTPException(status_code=404, detail=f"WAV file not found: {wav_filename}")
        
        print(f"[INFO] Sending WAV file {wav_filename} with question: {question}")
        
        # Prepare the files and data for the request
        files = {
            'file': (wav_filename, open(wav_path, 'rb'), 'audio/wav')
        }
        data = {
            'question': question
        }
        
        # Send the request to the external API
        response = requests.post(
            'http://152.70.188.165:18000/upload_and_ask/',
            files=files,
            data=data
        )
        
        # Check if the request was successful
        response.raise_for_status()
        
        # Return the response from the external API
        return response.json()
    
    except requests.RequestException as e:
        print(f"[ERROR] Request to external API failed: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to communicate with external API: {str(e)}")
    except Exception as e:
        print(f"[ERROR] Error in upload_and_ask: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Server error: {str(e)}")
    finally:
        # Close any open file handles if they were created
        if files and 'file' in files:
            try:
                files['file'][1].close()
            except Exception:
                pass


class ChatRequest(BaseModel):
    filename: str
    query: str
    model: str = "llama3.1:8b"

@app.post("/chat")
async def chat_with_transcript(request: ChatRequest):
    filename = request.filename
    if filename not in TRANSCRIPTIONS:
        raise HTTPException(status_code=404, detail="Transcription not found")
    
    data = TRANSCRIPTIONS[filename]
    if data.get("status") != "done":
        raise HTTPException(status_code=400, detail="Transcription not ready or failed")
    
    transcript = data.get("text", "")
    response = llm_service.generate_response(transcript, request.query, request.model)
    return {"response": response}

@app.get("/transcription/{wav_filename}")
def get_transcription(wav_filename: str):
    """Return transcription status and text (if available) for a processed WAV file."""
    if wav_filename not in TRANSCRIPTIONS:
        raise HTTPException(status_code=404, detail=f"Transcription not found: {wav_filename}")
    
    data = TRANSCRIPTIONS[wav_filename].copy()
    
    # Calculate elapsed time dynamically for processing status
    if data.get("status") == "processing" and data.get("started_at"):
        try:
            started = datetime.fromisoformat(data["started_at"])
            elapsed = (datetime.now() - started).total_seconds()
            data["elapsed_seconds"] = int(elapsed)
        except Exception:
            pass
    
    return data
