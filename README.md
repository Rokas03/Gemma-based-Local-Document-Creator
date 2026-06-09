# Gemma RAG Document Generator

A strictly local, lightweight web application that utilizes a local Gemma 12B model (via Ollama) and a pure-Python embedding engine to construct or modify `.docx` and `.pptx` documents based on your source files.

## Interface Preview
*(To view these screenshots, ensure the `assets/` folder is pushed to GitHub)*

### 1. Document Upload & Generation
![Upload Interface](assets/upload.png)

### 2. Interactive Rewrite Editor
![Interactive Editor](assets/editor.png)

## Architecture & Security
- **Frontend:** Vanilla HTML/JS/CSS with a dynamic file-queue UI.
- **Backend:** FastAPI (Python). Pure-Python Vector Search (Cosine Similarity).
- **Security:** 
  - **Memory Isolation:** Processes document templates completely in-memory using `io.BytesIO` without writing temporary files to disk. 
  - **XXE Protection:** Globally patches standard library XML parsers using `defusedxml` to prevent external entity injection when reading `.docx` templates.
  - **DoS Protection:** Prevents CPU lockups using an `asyncio.Semaphore(1)` to queue LLM embeddings, and enforces strict `Content-Length` header checks to drop oversized payloads before they hit disk.
- **Networking:** Defaults to `127.0.0.1` for single-user security, but supports `0.0.0.0` for Multi-User LAN deployment.

> **⚠️ PUBLIC DEPLOYMENT WARNING:**
> While this app is completely safe to run on a local trusted LAN (`0.0.0.0`) due to its in-memory upload architecture, it still provides unauthenticated access to your hardware's LLM compute capabilities. **Never** expose it directly to the public internet without putting it behind a strict authentication proxy (like Nginx with Basic Auth or Authelia) to prevent strangers from draining your compute resources.

## Requirements
- Python 3.10+
- Ollama installed locally with `gemma4:12b` pulled (`ollama run gemma4:12b`).

## Native Execution
1. Run the server using PowerShell (this will automatically pull the latest Ollama models and upgrade Python dependencies):
```powershell
.\run.ps1
```
2. Open `http://127.0.0.1:8000` in your web browser.

### Startup Configurations
You can customize the server behavior using flags in PowerShell:
```powershell
# Expose the server to your local network (LAN)
.\run.ps1 -PublicLAN

# Change the safe file-upload limit (Default is 5MB to optimize CPU embedding time)
.\run.ps1 -MaxUploadMB 15
```

## Docker Execution
1. Build and start:
```powershell
docker-compose up -d
```
*Note: Depending on your OS, Docker might need explicit host networking configured to reach the host's Ollama instance correctly.*
