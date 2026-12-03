(function () {
    'use strict';

    const buttons = Array.from(document.querySelectorAll(
        '[data-global-notifications-toggle]'));
    if (!buttons.length) return;

    let enabled = null;
    let pending = false;

    function render() {
        const label = enabled === null ? 'Загрузка уведомлений…'
            : enabled ? 'Выключить все уведомления'
                      : 'Включить все уведомления';
        buttons.forEach(button => {
            button.disabled = pending || enabled === null;
            button.setAttribute('aria-label', label);
            const text = button.querySelector('[data-notifications-label]');
            const icon = button.querySelector('[data-notifications-icon]');
            if (text) text.textContent = label;
            if (icon && enabled !== null) {
                icon.innerHTML = window.synapseIcon(
                    enabled ? 'bell-off' : 'bell');
            }
        });
    }

    function apply(value) {
        if (typeof value !== 'boolean') return;
        enabled = value;
        window.synapseNotificationsEnabled = value;
        const list = document.getElementById('contact-list');
        if (list) list.dataset.notificationsEnabled = value ? '1' : '0';
        render();
        document.dispatchEvent(new CustomEvent(
            'synapse:notifications-setting', {detail: {enabled: value}}));
    }

    window.synapseApplyNotificationPreference = function (value) {
        if (!pending) apply(value);
    };

    const initial = buttons.find(button =>
        button.hasAttribute('data-global-notifications-enabled'));
    if (initial) {
        apply(initial.dataset.globalNotificationsEnabled === '1');
    } else {
        render();
    }

    buttons.forEach(button => button.addEventListener('click', async () => {
        if (pending || enabled === null) return;
        pending = true;
        render();
        try {
            const response = await fetch('/api/notifications/settings', {
                method: 'POST',
                credentials: 'same-origin',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({enabled: !enabled}),
            });
            if (!response.ok) throw new Error('save_failed');
            const data = await response.json();
            pending = false;
            apply(data.enabled);
        } catch (error) {
            pending = false;
            render();
            alert('Не удалось изменить настройку уведомлений. Попробуйте ещё раз.');
        }
    }));

    if (initial) return;
    fetch('/api/notifications/settings', {
        credentials: 'same-origin', cache: 'no-store',
    }).then(response => {
        if (!response.ok) throw new Error('load_failed');
        return response.json();
    }).then(data => {
        if (!pending) apply(data.enabled);
    }).catch(() => {
        if (enabled === null) {
            buttons.forEach(button => {
                const text = button.querySelector('[data-notifications-label]');
                if (text) text.textContent = 'Не удалось загрузить уведомления';
            });
        }
    });
})();
