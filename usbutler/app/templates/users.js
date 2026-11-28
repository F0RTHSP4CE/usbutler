(() => {
    const byId = id => document.getElementById(id);
    const userList = byId('user-list');
    const users = [...userList.children];
    const search = byId('user-search');
    const statusFilter = byId('user-status');
    const filterForm = byId('user-filters');
    const clearFilters = byId('clear-user-filters');
    const tableScroll = byId('users-table-scroll');
    const tableHint = byId('users-table-hint');
    const searchKey = 'usbutler.users.search';
    const statusKey = 'usbutler.users.status';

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
        empty.cells[0].textContent = users.length ? 'No users match these filters.' : 'No users yet.';
        clearFilters.hidden = !search.value && !statusFilter.value;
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
    filterForm.addEventListener('submit', event => event.preventDefault());
    filterForm.addEventListener('reset', event => {
        event.preventDefault();
        search.value = '';
        statusFilter.value = '';
        sessionStorage.removeItem(searchKey);
        sessionStorage.removeItem(statusKey);
        filterUsers();
        search.focus();
    });
    filterUsers();

    const tableResize = new ResizeObserver(() => {
        const hasHiddenColumns = tableScroll.scrollWidth > tableScroll.clientWidth;
        tableHint.hidden = !hasHiddenColumns;
        if (hasHiddenColumns) tableScroll.setAttribute('aria-describedby', tableHint.id);
        else tableScroll.removeAttribute('aria-describedby');
    });
    tableResize.observe(tableScroll);
    tableResize.observe(tableScroll.querySelector('table'));

    async function runAction(control, action, onError = error => showAlert(error.message, 'danger')) {
        control.disabled = true;
        try {
            await action();
        } catch (error) {
            onError(error);
        } finally {
            control.disabled = false;
        }
    }

    function submitAction(form, action) {
        form.addEventListener('submit', event => {
            event.preventDefault();
            const button = form.querySelector('button[type="submit"]');
            if (!button.disabled) runAction(button, () => action(form));
        });
    }

    submitAction(byId('add-user-form'), async form => {
        const user = await api('POST', '/users', { username: form.elements.username.value.trim() });
        showNewUser(user.id);
    });

    function updateTokenDisplay(user, token) {
        const hasToken = Boolean(token);
        user.querySelector('[data-token-value]').value = token || '';
        user.querySelector('[data-token-reveal]').hidden = !hasToken;
        const status = user.querySelector('[data-token-status]');
        status.textContent = hasToken ? '✓' : 'none';
        status.classList.toggle('token-indicator', hasToken);
        status.title = hasToken ? 'API token active' : '';
        status.setAttribute('aria-label', hasToken ? 'API token active' : 'No API token');
        user.querySelector('[data-action="generate-token"]').textContent = hasToken ? 'regen' : 'generate';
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
        if (button) userActions[button.dataset.action](button.closest('tr'), button);
    });

    for (const user of users) {
        const endpoint = `/users/${user.dataset.userId}`;
        submitAction(user.querySelector('.username-form'), async form => {
            const username = form.elements.username.value.trim();
            if (username === user.dataset.username) return;
            await api('PATCH', endpoint, { username });
            location.reload();
        });
        const status = user.querySelector('[name="status"]');
        status.addEventListener('change', () => runAction(status, async () => {
            const result = await api('PATCH', endpoint, { status: status.value });
            user.dataset.status = result.status;
            user.classList.toggle('user-inactive', result.status === 'inactive');
            filterUsers();
        }, error => {
            status.value = user.dataset.status;
            showAlert(error.message, 'danger');
        }));
        const rotation = user.querySelector('[name="mifare_rotation_enabled"]');
        rotation.addEventListener('change', () => runAction(rotation, async () => {
            const result = await api('PATCH', endpoint, { mifare_rotation_enabled: rotation.checked });
            rotation.defaultChecked = result.mifare_rotation_enabled;
            user.querySelector('[data-rotation-status]').textContent = rotation.defaultChecked ? 'enabled' : 'disabled';
        }, error => {
            rotation.checked = rotation.defaultChecked;
            showAlert(error.message, 'danger');
        }));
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
