import os
import io
import math
import uuid
import time
import asyncio
import json
import uvicorn
import ollama
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, BackgroundTasks, Request
from fastapi.responses import StreamingResponse, FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from contextlib import asynccontextmanager
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel
from docx import Document
from pptx import Presentation
from pptx.util import Inches
import pypdf
import defusedxml

# Security: Globally patch the standard library XML parsers against XXE injection
defusedxml.defuse_stdlib()

# Global progress store
task_progress = {}
# Global results store for in-memory file delivery and draft states
task_results = {}

# Security: Global compute concurrency limit
generate_semaphore = asyncio.Semaphore(1)

async def memory_sweeper():
    """Background task to clear abandoned sessions from RAM based on last ping."""
    while True:
        try:
            await asyncio.sleep(600)  # Check every 10 minutes
            current_time = time.time()
            expired_tasks = []
            for tid, data in task_results.items():
                if current_time - data.get("last_activity", 0) > 3600: # 1 hour timeout
                    expired_tasks.append(tid)
            
            for tid in expired_tasks:
                del task_results[tid]
                if tid in task_progress:
                    del task_progress[tid]
        except asyncio.CancelledError:
            break
        except Exception as e:
            print(f"Sweeper error: {e}")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    sweeper_task = asyncio.create_task(memory_sweeper())
    yield
    # Shutdown
    sweeper_task.cancel()

app = FastAPI(title="Gemma-based Local Document Creator", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")


class RewriteRequest(BaseModel):
    task_id: str
    draft_text: str
    selected_text: str
    instruction: str

def extract_text_from_bytes(content_bytes: bytes, filename: str) -> str:
    ext = os.path.splitext(filename)[1].lower()
    text = ""
    try:
        if ext in ['.txt', '.md', '.csv']:
            text = content_bytes.decode('utf-8', errors='ignore')
        elif ext == '.docx':
            doc = Document(io.BytesIO(content_bytes))
            text = "\n".join([p.text for p in doc.paragraphs])
        elif ext == '.pdf':
            reader = pypdf.PdfReader(io.BytesIO(content_bytes))
            pages_text = []
            for page in reader.pages:
                extracted = page.extract_text()
                if extracted:
                    pages_text.append(extracted)
            text = "\n".join(pages_text)
    except Exception as e:
        print(f"Error reading {filename}: {e}")
    return text

def cosine_similarity(v1, v2):
    dot_product = sum(a * b for a, b in zip(v1, v2))
    magnitude1 = math.sqrt(sum(a * a for a in v1))
    magnitude2 = math.sqrt(sum(b * b for b in v2))
    if magnitude1 == 0 or magnitude2 == 0:
        return 0.0
    return dot_product / (magnitude1 * magnitude2)

def process_document(task_id: str, chunks: list, prompt: str, output_format: str, template_bytes: bytes, template_filename: str):
    try:
        if not chunks:
            task_progress[task_id] = "ERROR: No readable text found in folder."
            return

        task_progress[task_id] = "Generating prompt embedding..."
        try:
            prompt_emb = ollama.embeddings(model="nomic-embed-text", prompt=prompt)["embedding"]
        except Exception as e:
            task_progress[task_id] = f"ERROR: Ollama nomic-embed-text error: {str(e)}. Make sure to run 'ollama pull nomic-embed-text'"
            return
            
        ranked_chunks = []
        total_chunks = len(chunks)
        for i, chunk in enumerate(chunks):
            task_progress[task_id] = f"Embedding chunk {i+1} of {total_chunks}..."
            try:
                chunk_emb = ollama.embeddings(model="nomic-embed-text", prompt=chunk)["embedding"]
                sim = cosine_similarity(prompt_emb, chunk_emb)
                ranked_chunks.append((sim, chunk))
            except Exception as e:
                continue
                
        task_progress[task_id] = "Ranking context matches..."
        ranked_chunks.sort(key=lambda x: x[0], reverse=True)
        top_chunks = [c[1] for c in ranked_chunks[:5]]
        context = "\n".join(top_chunks)
        
        task_progress[task_id] = "Calling local Gemma to generate content (this may take a moment)..."
        system_prompt = f"Use the following context to answer the prompt. Context: {context}"
        
        try:
            response_stream = ollama.chat(model='gemma4:12b', messages=[
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': prompt}
            ], stream=True)
            
            generated_text = ""
            for chunk in response_stream:
                if 'message' in chunk and 'content' in chunk['message']:
                    generated_text += chunk['message']['content']
                    task_progress[task_id] = f"TEXT:{generated_text}"
        except Exception as e:
            try:
                task_progress[task_id] = "Fallback to gemma2:9b..."
                response_stream = ollama.chat(model='gemma2:9b', messages=[
                    {'role': 'system', 'content': system_prompt},
                    {'role': 'user', 'content': prompt}
                ], stream=True)
                
                generated_text = ""
                for chunk in response_stream:
                    if 'message' in chunk and 'content' in chunk['message']:
                        generated_text += chunk['message']['content']
                        task_progress[task_id] = f"TEXT:{generated_text}"
            except Exception as inner_e:
                task_progress[task_id] = f"ERROR: Ollama text gen error: Primary model failed with '{str(e)}'. Fallback model failed with '{str(inner_e)}'"
                return

        # Store draft, context, and initial activity ping for sweeper
        task_results[task_id] = {
            "text": generated_text,
            "context": context,
            "output_format": output_format,
            "template_bytes": template_bytes,
            "template_filename": template_filename,
            "last_activity": time.time()
        }
            
        task_progress[task_id] = f"DONE_DRAFT"
        
    except Exception as e:
        task_progress[task_id] = f"ERROR: An unexpected error occurred: {str(e)}"

@app.get("/")
def read_root():
    return FileResponse("static/index.html")

@app.get("/api/config")
def get_config():
    limit = int(os.environ.get("MAX_UPLOAD_MB", 5))
    return JSONResponse(content={"max_upload_mb": limit})

@app.post("/api/generate")
async def api_generate(
    request: Request,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    prompt: str = Form(...),
    output_format: str = Form(...),
    template: UploadFile = File(None)
):
    limit_mb = int(os.environ.get("MAX_UPLOAD_MB", 5))
    
    # Security: Fast Storage DoS prevention via Content-Length header check
    if request.headers.get("content-length"):
        content_length = int(request.headers.get("content-length"))
        if content_length > limit_mb * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"Payload Too Large. The incoming stream exceeds the {limit_mb}MB limit.")

    template_bytes = await template.read() if template and template.filename else None
    template_filename = template.filename if template and template.filename else ""
    
    task_id = str(uuid.uuid4())
    task_progress[task_id] = "Extracting text from uploaded files in-memory..."
    
    chunks = []
    limit_mb = int(os.environ.get("MAX_UPLOAD_MB", 5))
    MAX_TOTAL_SIZE_BYTES = limit_mb * 1024 * 1024
    total_size_read = 0
    
    for file in files:
        if file.filename:
            # Check file size safely before loading into RAM
            file.file.seek(0, 2)
            size = file.file.tell()
            file.file.seek(0)
            
            total_size_read += size
            
            # Security: Prevent Memory Exhaustion DoS by limiting total batch size
            if total_size_read > MAX_TOTAL_SIZE_BYTES:
                raise HTTPException(status_code=413, detail=f"Payload Too Large. Maximum allowed total size is {limit_mb}MB.")
                
            content_bytes = await file.read()
            
            # Unblock the async event loop by throwing heavy PDF extraction into a threadpool
            content = await run_in_threadpool(extract_text_from_bytes, content_bytes, file.filename)
            if content.strip():
                chunk_size = 1000
                for i in range(0, len(content), chunk_size):
                    chunks.append(content[i:i+chunk_size])
    
    async def semaphore_process():
        # Security: Prevent CPU lockups by forcing sequential processing globally
        async with generate_semaphore:
            await run_in_threadpool(
                process_document, 
                task_id, 
                chunks, 
                prompt, 
                output_format, 
                template_bytes, 
                template_filename
            )
            
    background_tasks.add_task(semaphore_process)
    
    return JSONResponse(content={"task_id": task_id})

@app.get("/api/progress/{task_id}")
async def api_progress(task_id: str):
    async def event_stream():
        last_status = ""
        while True:
            if task_id not in task_progress:
                yield f"data: {json.dumps({'status': 'ERROR: Task not found'})}\n\n"
                break
            
            status = task_progress[task_id]
            if status != last_status:
                yield f"data: {json.dumps({'status': status})}\n\n"
                last_status = status
                
            if status.startswith("DONE") or status.startswith("ERROR"):
                break
                
            await asyncio.sleep(0.1)
            
    return StreamingResponse(event_stream(), media_type="text/event-stream")

@app.get("/api/draft/{task_id}")
async def get_draft(task_id: str):
    if task_id not in task_results:
        raise HTTPException(status_code=404, detail="Draft not found or expired")
    
    # Update activity ping to prevent sweeper deletion
    task_results[task_id]["last_activity"] = time.time()
    return JSONResponse(content={"text": task_results[task_id]["text"]})

@app.post("/api/rewrite")
async def rewrite_selection(req: RewriteRequest):
    if req.task_id not in task_results:
        raise HTTPException(status_code=404, detail="Session expired")
        
    # Update activity ping to prevent sweeper deletion
    task_results[req.task_id]["last_activity"] = time.time()
    context = task_results[req.task_id]["context"]
    
    static_system_prompt = f"""You are an expert document editor.
Here is the background context from the user's source files:
{context}
"""

    user_message = f"""The current full document draft is:
---
{req.draft_text}
---

I have highlighted this specific part:
"{req.selected_text}"

My instruction for the highlighted part: {req.instruction}

Write ONLY the replacement text for the highlighted part. Do not include surrounding text, explanations, or tags. Just the new text."""

    async def event_stream():
        yield f"data: {json.dumps({'status': 'PROCESSING'})}\n\n"
        try:
            response_stream = ollama.chat(model='gemma4:12b', messages=[
                {'role': 'system', 'content': static_system_prompt},
                {'role': 'user', 'content': user_message}
            ], stream=True)
            for chunk in response_stream:
                if 'message' in chunk and 'content' in chunk['message']:
                    token = chunk['message']['content']
                    yield f"data: {json.dumps({'token': token})}\n\n"
            yield f"data: {json.dumps({'status': 'DONE'})}\n\n"
        except Exception as e:
            try:
                response_stream = ollama.chat(model='gemma2:9b', messages=[
                    {'role': 'system', 'content': static_system_prompt},
                    {'role': 'user', 'content': user_message}
                ], stream=True)
                for chunk in response_stream:
                    if 'message' in chunk and 'content' in chunk['message']:
                        token = chunk['message']['content']
                        yield f"data: {json.dumps({'token': token})}\n\n"
                yield f"data: {json.dumps({'status': 'DONE'})}\n\n"
            except Exception as inner_e:
                yield f"data: {json.dumps({'status': 'ERROR', 'message': f'Primary model failed: {str(e)}. Fallback failed: {str(inner_e)}'})}\n\n"
                
    return StreamingResponse(event_stream(), media_type="text/event-stream")

@app.post("/api/export")
async def api_export(task_id: str = Form(...), final_text: str = Form(...)):
    if task_id not in task_results:
        raise HTTPException(status_code=404, detail="Session expired")
        
    data = task_results[task_id]
    output_format = data["output_format"]
    template_bytes = data["template_bytes"]
    template_filename = data["template_filename"]
    
    output_stream = io.BytesIO()
    if output_format == "docx":
        if template_bytes and template_filename.endswith('.docx'):
            doc = Document(io.BytesIO(template_bytes))
        else:
            doc = Document()
        doc.add_paragraph(final_text)
        doc.save(output_stream)
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        filename = "final_document.docx"
        
    elif output_format == "pptx":
        if template_bytes and template_filename.endswith('.pptx'):
            prs = Presentation(io.BytesIO(template_bytes))
        else:
            prs = Presentation()
            blank_slide_layout = prs.slide_layouts[6]
            slide = prs.slides.add_slide(blank_slide_layout)
            txBox = slide.shapes.add_textbox(left=Inches(1), top=Inches(1), width=Inches(8), height=Inches(5))
            txBox.text_frame.text = final_text
        prs.save(output_stream)
        media_type = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        filename = "final_document.pptx"
        
    output_stream.seek(0)
    
    # Cleanup memory proactively after successful export
    del task_results[task_id]
    if task_id in task_progress:
        del task_progress[task_id]
        
    return StreamingResponse(
        output_stream,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
