(() => {
    const byId = id => document.getElementById(id);
    const userList = byId('user-list');
    const users = [...userList.children];
    const search = byId('user-search');
    const statusFilter = byId('user-status');
    const searchKey = 'usbutler.users.search';
    const statusKey = 'usbutler.users.status';
    let managedUser;

    function filterUsers() {
        const query = search.value.trim().toLowerCase();
        const idQuery = query.replace(/^#/, '');
        let count = 0;
        for (const user of users) {
            const matchesText = !query || user.dataset.username.toLowerCase().includes(query)
                || user.dataset.userId === idQuery;
            const matchesStatus = !statusFilter.value || user.dataset.status === statusFilter.value;
            user.hidden = !(matchesText && matchesStatus);
            count += Number(!user.hidden);
        }
        byId('user-results').textContent = count === users.length
            ? `${count} ${count === 1 ? 'user' : 'users'}`
            : `${count} of ${users.length} users`;
        const empty = byId('user-empty');
        empty.hidden = count > 0;
        empty.textContent = users.length ? 'No users match these filters.' : 'No users yet.';
    }

    function setManagedUser(user) {
        for (const entry of [managedUser, user]) {
            if (!entry) continue;
            const button = entry.querySelector('[data-action="manage"]');
            const expanded = entry === user;
            button.setAttribute('aria-expanded', String(expanded));
            button.setAttribute('aria-label', `${expanded ? 'Close settings for' : 'Manage'} ${entry.dataset.username}`);
            button.textContent = expanded ? 'Close' : 'Manage';
            byId(button.getAttribute('aria-controls')).hidden = !expanded;
        }
        managedUser = user;
    }

    function setUserAnchor(userId) {
        const url = new URL(location.href);
        url.hash = userId ? `user-${userId}` : '';
        history.replaceState(null, '', url);
    }

    function showNewUser(userId) {
        sessionStorage.removeItem(searchKey);
        sessionStorage.removeItem(statusKey);
        setUserAnchor(userId);
        location.reload();
    }

    search.value = sessionStorage.getItem(searchKey) || '';
    statusFilter.value = sessionStorage.getItem(statusKey) || '';
    search.addEventListener('input', () => {
        sessionStorage.setItem(searchKey, search.value);
        filterUsers();
    });
    statusFilter.addEventListener('change', () => {
        sessionStorage.setItem(statusKey, statusFilter.value);
        filterUsers();
    });
    filterUsers();
    setManagedUser(users.find(user => `#${user.id}` === location.hash));

    async function runAction(button, action, onError = error => showAlert(error.message, 'danger')) {
        button.disabled = true;
        try {
            await action();
        } catch (error) {
            onError(error);
        } finally {
            button.disabled = false;
        }
    }

    function submitAction(form, action, onError) {
        form.addEventListener('submit', event => {
            event.preventDefault();
            const button = form.querySelector('button[type="submit"]');
            if (!button.disabled) runAction(button, () => action(form), onError);
        });
    }

    const addUserDialog = byId('add-user-dialog');
    const addUserForm = byId('add-user-form');
    const addUserError = byId('add-user-error');
    byId('add-user').addEventListener('click', () => {
        addUserForm.reset();
        addUserError.hidden = true;
        addUserDialog.showModal();
    });
    byId('cancel-add-user').addEventListener('click', () => addUserDialog.close());
    submitAction(addUserForm, async form => {
        addUserError.hidden = true;
        const user = await api('POST', '/users', { username: form.elements.username.value.trim() });
        showNewUser(user.id);
    }, error => {
        addUserError.textContent = error.message;
        addUserError.hidden = false;
    });

    const bulkRotation = byId('bulk-rotation');
    bulkRotation.addEventListener('click', () => {
        const enabled = bulkRotation.dataset.enabled === 'true';
        if (!confirm(`${enabled ? 'Enable' : 'Disable'} MIFARE rotation for all users?`)) return;
        runAction(bulkRotation, async () => {
            await api('PATCH', '/users/mifare-rotation/all', { enabled });
            location.reload();
        });
    });

    function updateTokenDisplay(user, token) {
        const hasToken = Boolean(token);
        user.querySelector('[data-token-value]').value = token || '';
        user.querySelector('[data-token-reveal]').hidden = !hasToken;
        user.querySelector('[data-token-status]').textContent = hasToken ? 'API token active' : 'No API token';
        user.querySelector('[data-action="generate-token"]').textContent = hasToken ? 'Regenerate token' : 'Generate token';
        user.querySelector('[data-action="revoke-token"]').hidden = !hasToken;
    }

    async function copyToken(user) {
        const input = user.querySelector('[data-token-value]');
        try {
            await navigator.clipboard.writeText(input.value);
            showAlert('Token copied');
        } catch {
            input.focus();
            input.select();
            showAlert('Token selected. Use your device’s copy command.');
        }
    }

    const userActions = {
        manage(user) {
            const next = managedUser === user ? undefined : user;
            setManagedUser(next);
            setUserAnchor(next?.dataset.userId);
        },
        'delete-card'(user, button) {
            if (!confirm('Remove this card?')) return;
            runAction(button, async () => {
                await api('DELETE', `/identifiers/${button.dataset.cardId}`);
                location.reload();
            });
        },
        'delete-user'(user, button) {
            if (!confirm(`Delete ${user.dataset.username}? Their cards and jingles will also be deleted.`)) return;
            runAction(button, async () => {
                await api('DELETE', `/users/${user.dataset.userId}`);
                setUserAnchor();
                location.reload();
            });
        },
        'generate-token'(user, button) {
            const revoke = user.querySelector('[data-action="revoke-token"]');
            if (revoke.disabled || (!revoke.hidden && !confirm('Generate a new token? The current token will stop working.'))) return;
            runAction(button, async () => {
                const result = await api('POST', `/users/${user.dataset.userId}/regenerate-token`);
                updateTokenDisplay(user, result.token);
            });
        },
        'revoke-token'(user, button) {
            const generate = user.querySelector('[data-action="generate-token"]');
            if (generate.disabled || !confirm('Revoke this API token? The user will lose API access.')) return;
            runAction(button, async () => {
                const endpoint = `/users/${user.dataset.userId}`;
                await api('POST', `${endpoint}/revoke-token`);
                updateTokenDisplay(user, null);
                await api('PATCH', endpoint, { allowed_sources: [] });
                user.querySelector('[name="sources"]').value = '';
                showAlert('Token revoked');
            });
        },
        'copy-token': copyToken,
    };

    userList.addEventListener('click', event => {
        const button = event.target.closest('button[data-action]');
        if (button) userActions[button.dataset.action](button.closest('.user-item'), button);
    });

    for (const user of users) {
        const endpoint = `/users/${user.dataset.userId}`;
        submitAction(user.querySelector('.account-form'), async form => {
            const { username, status, mifare_rotation_enabled: rotation } = form.elements;
            const changes = {};
            if (username.value.trim() !== username.defaultValue) changes.username = username.value.trim();
            if (!status.selectedOptions[0].defaultSelected) changes.status = status.value;
            if (rotation.checked !== rotation.defaultChecked) changes.mifare_rotation_enabled = rotation.checked;
            if (!Object.keys(changes).length) return;
            await api('PATCH', endpoint, changes);
            location.reload();
        });
        submitAction(user.querySelector('.sources-form'), async form => {
            const allowed_sources = form.elements.sources.value.split(',').map(source => source.trim()).filter(Boolean);
            await api('PATCH', endpoint, { allowed_sources });
            showAlert('IP ranges saved');
        });
    }

    const assignScanForm = byId('assign-scan');
    const createScanForm = byId('create-scan-user');
    const scanActions = byId('scan-actions');
    const newerScanButton = byId('show-new-scan');
    const initialScan = byId('initial-scan');
    let visibleScan = initialScan ? JSON.parse(initialScan.textContent) : {};
    let newerScan;

    function showScanTime(scan) {
        const time = byId('scan-time');
        time.textContent = scan.scanned_at?.slice(11, 19) || '';
        if (scan.scanned_at) time.dateTime = scan.scanned_at;
    }

    function showScan(scan) {
        visibleScan = scan;
        newerScanButton.hidden = true;
        const hasCard = Boolean(scan.value);
        byId('scan-empty').hidden = hasCard;
        byId('scan-details').hidden = !hasCard;
        byId('scan-id').textContent = hasCard ? `${scan.type} ${scan.masked_value}` : '';
        showScanTime(scan);
        byId('scan-state').textContent = scan.user_id
            ? `Assigned to ${scan.username}`
            : scan.identifier_id ? 'Registered, unassigned' : 'Unregistered card';
        scanActions.hidden = !hasCard || Boolean(scan.user_id);
        assignScanForm.reset();
        createScanForm.reset();
        byId('create-from-scan').open = false;
    }

    function assignCard(scan, userId) {
        if (scan.identifier_id) return api('POST', `/identifiers/${scan.identifier_id}/assign/${userId}`);
        return api('POST', '/identifiers', { value: scan.value, type: scan.type, user_id: userId });
    }

    submitAction(assignScanForm, async form => {
        const userId = Number(form.elements.user_id.value);
        await assignCard(visibleScan, userId);
        setUserAnchor(userId);
        location.reload();
    });
    submitAction(createScanForm, async form => {
        const scan = visibleScan;
        const user = await api('POST', '/users', { username: form.elements.username.value.trim() });
        try {
            await assignCard(scan, user.id);
        } catch (error) {
            throw new Error(`User created. Card assignment failed. ${error.message}`);
        }
        showNewUser(user.id);
    });
    submitAction(byId('manual-card'), async form => {
        const { user_id, type, value } = form.elements;
        await api('POST', '/identifiers', { user_id: Number(user_id.value), type: type.value, value: value.value.trim() });
        setUserAnchor(user_id.value);
        location.reload();
    });

    function hasScanDraft() {
        return scanActions.matches(':focus-within') || assignScanForm.elements.user_id.value
            || createScanForm.elements.username.value;
    }

    let polling = false;
    async function pollScan() {
        if (polling || document.hidden) return;
        polling = true;
        try {
            const scan = await api('GET', '/identifiers/last-scan');
            const sameCard = ['value', 'type', 'identifier_id', 'user_id', 'username']
                .every(key => (scan[key] ?? null) === (visibleScan[key] ?? null));
            if (sameCard) {
                if (scan.scanned_at !== visibleScan.scanned_at) showScanTime(scan);
                visibleScan = scan;
                newerScanButton.hidden = true;
            } else if (hasScanDraft()) {
                newerScan = scan;
                newerScanButton.hidden = false;
            } else {
                showScan(scan);
            }
        } catch {
            // Keep showing the last successful scan until the reader can be checked again.
        } finally {
            polling = false;
        }
    }

    newerScanButton.addEventListener('click', () => showScan(newerScan));
    if (initialScan) showScan(visibleScan);
    if (getApiKey()) {
        pollScan();
        setInterval(pollScan, 3000);
    }
})();
