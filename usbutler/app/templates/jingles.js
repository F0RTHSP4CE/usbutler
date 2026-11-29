const jingleUsers = document.getElementById('jingle-users-table');
const uploadLimit = Number(jingleUsers.dataset.uploadLimit);
const clipTemplate = document.getElementById('jingle-clip-template');
const jingleAudio = document.getElementById('jingle-audio');
let previewUrl = null;
let previewRequest = 0;

function showJingleError(row, message) {
    const error = row.querySelector('[data-error]');
    error.textContent = message;
    error.hidden = !message;
}

async function runJingleAction(row, pending, action) {
    const buttons = row.querySelectorAll('button');
    const status = row.querySelector('[data-status]');
    buttons.forEach(button => button.disabled = true);
    status.textContent = pending;
    showJingleError(row, '');
    try {
        status.textContent = await action();
    } catch (error) {
        status.textContent = '';
        showJingleError(row, error.message);
    } finally {
        buttons.forEach(button => button.disabled = false);
    }
}

function updateJingleRow(row) {
    const count = row.querySelector('[data-clip-list]').children.length;
    row.querySelector('[data-empty]').hidden = count > 0;
    row.querySelector('[data-overwrite]').hidden = count < 3;
}

function updateJingleClip(row, clip) {
    const list = row.querySelector('[data-clip-list]');
    const existing = list.querySelector(`[data-slot="${clip.slot}"]`);
    const item = existing || clipTemplate.content.firstElementChild.cloneNode(true);
    item.dataset.slot = clip.slot;
    item.querySelector('[data-clip-summary]').textContent =
        `Jingle ${clip.slot} · ${clip.duration_seconds.toFixed(2)} s`;
    item.querySelector('[data-clip-actions]').setAttribute(
        'aria-label', `Jingle ${clip.slot} for ${row.dataset.username}`,
    );
    if (!existing) {
        const next = Array.from(list.children).find(child => Number(child.dataset.slot) > clip.slot);
        list.insertBefore(item, next || null);
    }
    updateJingleRow(row);
}

function clearJinglePreview(row) {
    if (!previewUrl || (row && !row.contains(jingleAudio))) return;
    jingleAudio.pause();
    jingleAudio.removeAttribute('src');
    jingleAudio.load();
    jingleAudio.hidden = true;
    URL.revokeObjectURL(previewUrl);
    previewUrl = null;
}

function listenToJingle(row, endpoint, slot) {
    const request = ++previewRequest;
    return runJingleAction(row, 'Loading preview…', async () => {
        const response = await apiRequest('GET', `${endpoint}/${slot}`);
        const clip = await response.blob();
        if (request !== previewRequest) return '';
        clearJinglePreview();
        previewUrl = URL.createObjectURL(clip);
        row.querySelector('[data-jingles]').append(jingleAudio);
        jingleAudio.setAttribute('aria-label', `Jingle ${slot} preview for ${row.dataset.username}`);
        jingleAudio.src = previewUrl;
        jingleAudio.hidden = false;
        try {
            await jingleAudio.play();
        } catch (error) {
            if (request !== previewRequest) return '';
            if (error.name === 'NotAllowedError') return 'Press play to listen to the preview.';
            throw error;
        }
        return '';
    });
}

jingleUsers.addEventListener('click', event => {
    const button = event.target.closest('button[data-action]');
    if (!button) return;
    const row = button.closest('tr');
    const endpoint = `/users/${row.dataset.userId}/jingles`;
    const item = button.closest('[data-slot]');
    const slot = item?.dataset.slot;
    if (button.dataset.action === 'listen') {
        listenToJingle(row, endpoint, slot);
    } else if (button.dataset.action === 'delete') {
        if (!confirm(`Delete jingle ${slot} for ${row.dataset.username}?`)) return;
        runJingleAction(row, 'Deleting jingle…', async () => {
            await api('DELETE', `${endpoint}/${slot}`);
            clearJinglePreview(row);
            item.remove();
            updateJingleRow(row);
            return `Jingle ${slot} deleted.`;
        });
    } else {
        const fileInput = row.querySelector('input[type="file"]');
        fileInput.dataset.slot = slot || '';
        fileInput.click();
    }
});

jingleUsers.addEventListener('change', event => {
    const fileInput = event.target;
    if (!fileInput.matches('input[type="file"]')) return;
    const file = fileInput.files[0];
    if (!file) return;
    fileInput.value = '';
    const row = fileInput.closest('tr');
    if (file.size > uploadLimit) {
        row.querySelector('[data-status]').textContent = '';
        showJingleError(row, `Choose an audio file up to ${uploadLimit / 1000000} MB.`);
        return;
    }
    const endpoint = `/users/${row.dataset.userId}/jingles`;
    const slot = fileInput.dataset.slot;
    runJingleAction(row, slot ? 'Replacing jingle…' : 'Uploading jingle…', async () => {
        const response = await apiRequest(slot ? 'PUT' : 'POST', slot ? `${endpoint}/${slot}` : endpoint, { body: file });
        const clip = await response.json();
        clearJinglePreview(row);
        updateJingleClip(row, clip);
        return `Jingle ${clip.slot} ${slot ? 'replaced' : 'uploaded'}.`;
    });
});

window.addEventListener('pagehide', () => {
    ++previewRequest;
    clearJinglePreview();
});
