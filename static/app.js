let currentTaskId = null;

let queuedFiles = [];

let maxUploadMB = 5;

// Fetch config on load
fetch('/api/config')
    .then(res => res.json())
    .then(data => {
        maxUploadMB = data.max_upload_mb;
    })
    .catch(err => console.error("Config fetch error:", err));

const fileInput = document.getElementById('fileInput');
const addFilesBtn = document.getElementById('addFilesBtn');
const fileListContainer = document.getElementById('fileListContainer');

addFilesBtn.addEventListener('click', () => {
    fileInput.click();
});

fileInput.addEventListener('change', (e) => {
    const newFiles = Array.from(e.target.files);
    
    // Check for duplicates
    newFiles.forEach(newFile => {
        const isDuplicate = queuedFiles.some(f => f.name === newFile.name && f.size === newFile.size);
        if (!isDuplicate) {
            queuedFiles.push(newFile);
        }
    });
    
    updateFileListUI();
    // Reset input so the same files can be selected again if needed
    fileInput.value = '';
});

function updateFileListUI() {
    // Remove old warning if it exists
    const oldWarning = document.getElementById('sizeWarning');
    if (oldWarning) {
        oldWarning.remove();
    }
    const submitBtn = document.getElementById('submitBtn');
    
    if (queuedFiles.length === 0) {
        fileListContainer.innerHTML = "No files added yet. Click '+ Add Files' to select documents.";
        submitBtn.disabled = false;
        return;
    }
    
    fileListContainer.innerHTML = '';
    const ul = document.createElement('ul');
    ul.style.listStyleType = 'none';
    ul.style.padding = '0';
    ul.style.margin = '0';
    
    let totalSize = 0;
    
    queuedFiles.forEach((file, index) => {
        totalSize += file.size;
        const li = document.createElement('li');
        li.style.display = 'flex';
        li.style.justifyContent = 'space-between';
        li.style.padding = '5px 0';
        li.style.borderBottom = '1px solid rgba(255,255,255,0.05)';
        
        const nameSpan = document.createElement('span');
        nameSpan.textContent = file.name;
        
        const removeBtn = document.createElement('button');
        removeBtn.type = 'button';
        removeBtn.innerHTML = '&times;';
        removeBtn.style.background = 'transparent';
        removeBtn.style.color = '#ff6b6b';
        removeBtn.style.border = 'none';
        removeBtn.style.cursor = 'pointer';
        removeBtn.style.fontSize = '1.2rem';
        removeBtn.style.padding = '0 5px';
        
        removeBtn.onclick = () => {
            queuedFiles.splice(index, 1);
            updateFileListUI();
        };
        
        li.appendChild(nameSpan);
        li.appendChild(removeBtn);
        ul.appendChild(li);
    });
    
    fileListContainer.appendChild(ul);
    
    // Loud Warning Logic
    const maxBytes = maxUploadMB * 1024 * 1024;
    if (totalSize > maxBytes) {
        const warningDiv = document.createElement('div');
        warningDiv.id = 'sizeWarning';
        warningDiv.style.color = '#ff6b6b';
        warningDiv.style.marginTop = '15px';
        warningDiv.style.fontWeight = 'bold';
        warningDiv.style.padding = '12px';
        warningDiv.style.border = '2px solid #ff6b6b';
        warningDiv.style.borderRadius = '6px';
        warningDiv.style.background = 'rgba(255, 107, 107, 0.1)';
        warningDiv.innerHTML = `⚠️ OVERSIZE WARNING: You selected ${(totalSize/1024/1024).toFixed(2)} MB of files. This exceeds the server's safe processing limit of ${maxUploadMB} MB. <br><br>Please click the red 'X' to remove some files before generating, otherwise your server may freeze.`;
        
        fileListContainer.parentNode.insertBefore(warningDiv, fileListContainer.nextSibling);
        submitBtn.disabled = true;
    } else {
        submitBtn.disabled = false;
    }
}

document.getElementById('generateForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    
    if (queuedFiles.length === 0) {
        alert("Please add at least one source document.");
        return;
    }
    
    const form = e.target;
    const submitBtn = document.getElementById('submitBtn');
    const statusDiv = document.getElementById('status');
    const editorView = document.getElementById('editorView');
    
    // Reset status
    statusDiv.className = 'loading';
    statusDiv.textContent = 'Initializing request...';
    statusDiv.classList.remove('hidden');
    editorView.classList.add('hidden');
    
    submitBtn.disabled = true;
    
    const formData = new FormData();
    for (let i = 0; i < queuedFiles.length; i++) {
        formData.append('files', queuedFiles[i]);
    }
    
    formData.append('prompt', document.getElementById('prompt').value);
    
    const outputFormat = document.getElementById('outputFormat').value;
    formData.append('output_format', outputFormat);
    
    const templateFile = document.getElementById('templateFile').files[0];
    if (templateFile) {
        formData.append('template', templateFile);
    }
    
    try {
        statusDiv.textContent = 'Uploading files into memory...';
        
        // 1. Submit the form to start the background task
        const response = await fetch('/api/generate', {
            method: 'POST',
            body: formData
        });
        
        if (!response.ok) {
            let errorMsg = 'An unknown error occurred.';
            try {
                const errorData = await response.json();
                errorMsg = errorData.detail || errorMsg;
            } catch (err) {
                errorMsg = await response.text();
            }
            throw new Error(errorMsg);
        }
        
        const data = await response.json();
        currentTaskId = data.task_id;
        
        // 2. Connect to the SSE endpoint to stream progress
        const eventSource = new EventSource(`/api/progress/${currentTaskId}`);
        
        eventSource.onmessage = async function(event) {
            const dataObj = JSON.parse(event.data);
            const message = dataObj.status;
            
            if (message.startsWith('TEXT:')) {
                const textContent = message.substring(5);
                if (textContent.trim() === "") {
                    statusDiv.innerText = "Gemma is reading the context (this may take 1-3 minutes for a 12B model)...\n\nProcessing...";
                } else {
                    statusDiv.innerText = "Generating from Gemma:\n\n" + textContent;
                }
            } else if (!message.startsWith('DONE')) {
                statusDiv.textContent = message;
            }
            
            if (message === 'DONE_DRAFT') {
                eventSource.close();
                statusDiv.className = 'success';
                statusDiv.textContent = 'Draft generated! You can now review and refine it.';
                
                // Fetch the draft and show Editor View
                const draftResponse = await fetch(`/api/draft/${currentTaskId}`);
                const draftData = await draftResponse.json();
                document.getElementById('draftEditor').value = draftData.text;
                
                form.style.display = 'none'; // Hide upload form
                statusDiv.classList.add('hidden'); // Hide status
                editorView.classList.remove('hidden'); // Show editor
                
            } else if (message.startsWith('ERROR')) {
                eventSource.close();
                statusDiv.className = 'error';
                submitBtn.disabled = false;
                statusDiv.textContent = message;
            }
        };
        
        eventSource.onerror = function(event) {
            eventSource.close();
            statusDiv.className = 'error';
            statusDiv.textContent = 'Lost connection to the server while tracking progress.';
            submitBtn.disabled = false;
        };
        
    } catch (error) {
        statusDiv.className = 'error';
        statusDiv.textContent = `Error: ${error.message}`;
        submitBtn.disabled = false;
    }
});

// Editor Highlighting Logic
const draftEditor = document.getElementById('draftEditor');
const rewriteToolbar = document.getElementById('rewriteToolbar');
const rewriteInstruction = document.getElementById('rewriteInstruction');
const rewriteBtn = document.getElementById('rewriteBtn');
const exportBtn = document.getElementById('exportBtn');

let currentSelection = { start: 0, end: 0, text: "" };

function checkSelection() {
    const start = draftEditor.selectionStart;
    const end = draftEditor.selectionEnd;
    if (start !== end) {
        currentSelection = {
            start: start,
            end: end,
            text: draftEditor.value.substring(start, end)
        };
        rewriteToolbar.classList.remove('hidden');
        rewriteInstruction.focus();
    } else {
        rewriteToolbar.classList.add('hidden');
    }
}

draftEditor.addEventListener('mouseup', checkSelection);
draftEditor.addEventListener('keyup', checkSelection);

// Rewrite Logic
rewriteBtn.addEventListener('click', async () => {
    const instruction = rewriteInstruction.value.trim();
    if (!instruction) {
        alert("Please provide an instruction for how to rewrite the selected text.");
        return;
    }

    const { start, end, text } = currentSelection;
    const currentDraft = draftEditor.value;

    const originalBtnText = rewriteBtn.textContent;
    rewriteBtn.disabled = true;
    rewriteBtn.textContent = "Gemma is reading... (may take 1-3 mins)";
    rewriteInstruction.disabled = true;
    draftEditor.disabled = true;
    
    // Replace highlighted text with an indicator
    const loadingIndicator = "[Gemma is evaluating context...]";
    draftEditor.value = currentDraft.substring(0, start) + loadingIndicator + currentDraft.substring(end);
    let cursor = start;
    let firstTokenReceived = false;

    try {
        const response = await fetch('/api/rewrite', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                task_id: currentTaskId,
                draft_text: currentDraft,
                selected_text: text,
                instruction: instruction
            })
        });

        const reader = response.body.getReader();
        const decoder = new TextDecoder("utf-8");

        while (true) {
            const { value, done } = await reader.read();
            if (done) break;
            
            const chunk = decoder.decode(value);
            const lines = chunk.split('\n');
            
            for (const line of lines) {
                if (line.startsWith('data: ')) {
                    const data = JSON.parse(line.substring(6));
                    
                    if (data.status === 'PROCESSING') {
                        // Connection established, wait for TTFT
                        continue;
                    }

                    if (data.token !== undefined) {
                        if (!firstTokenReceived) {
                            // Remove the indicator once real text starts arriving
                            draftEditor.value = draftEditor.value.substring(0, start) + draftEditor.value.substring(start + loadingIndicator.length);
                            firstTokenReceived = true;
                            rewriteBtn.textContent = "Writing...";
                        }
                        
                        draftEditor.value = draftEditor.value.substring(0, cursor) + data.token + draftEditor.value.substring(cursor);
                        cursor += data.token.length;
                        // Scroll to cursor
                        draftEditor.focus();
                        draftEditor.setSelectionRange(cursor, cursor);
                    } else if (data.status === 'ERROR') {
                        alert("Error generating text: " + data.message);
                        break;
                    }
                }
            }
        }
    } catch (error) {
        alert("Rewrite error: " + error.message);
    } finally {
        rewriteBtn.disabled = false;
        rewriteBtn.textContent = originalBtnText;
        rewriteInstruction.disabled = false;
        draftEditor.disabled = false;
        rewriteToolbar.classList.add('hidden');
        rewriteInstruction.value = "";
    }
});

// Export Logic
exportBtn.addEventListener('click', async () => {
    const final_text = draftEditor.value;
    
    exportBtn.disabled = true;
    exportBtn.textContent = "Exporting...";

    const formData = new FormData();
    formData.append('task_id', currentTaskId);
    formData.append('final_text', final_text);

    try {
        const response = await fetch('/api/export', {
            method: 'POST',
            body: formData
        });

        if (!response.ok) {
            throw new Error("Export failed. Your session may have expired.");
        }

        const blob = await response.blob();
        
        // Get filename from Content-Disposition header if possible
        let filename = "generated_document";
        const disposition = response.headers.get('Content-Disposition');
        if (disposition && disposition.indexOf('filename=') !== -1) {
            filename = disposition.split('filename=')[1];
        }

        // Trigger download
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        window.URL.revokeObjectURL(url);
        
        exportBtn.textContent = "Export Successful!";
        setTimeout(() => { exportBtn.textContent = "Export Final Document"; }, 3000);
        
    } catch (error) {
        alert(error.message);
        exportBtn.textContent = "Export Final Document";
    } finally {
        exportBtn.disabled = false;
    }
});
