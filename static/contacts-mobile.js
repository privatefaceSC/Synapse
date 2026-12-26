/* Mobile navigation shares the desktop list, polling, composer and action handlers. */
(() => {
    'use strict';
    const $ = (s, root = document) => root.querySelector(s);
    const all = (s, root = document) => [...root.querySelectorAll(s)];
    const icon = window.synapseIcon;
    const narrow = matchMedia('(max-width:767.98px)');
    const active = () => narrow.matches;
    const list = $('#contact-list');
    const column = $('#col-list');
    // On touch release Chrome may synthesize a click on the newly opened
    // action under the finger. Only a fresh press may activate that action.
    let pointerDown = false, consumed = false;
    window.addEventListener('pointerdown', () => { pointerDown = true; consumed = false; },true);
    window.addEventListener('pointerup', () => { pointerDown = false; },true);
    window.addEventListener('pointercancel', () => { pointerDown = false; },true);
    function consumeHold() { if (pointerDown) consumed = true; }
    window.addEventListener('touchend', e => {
        if (consumed && e.cancelable) e.preventDefault();
    }, {capture:true, passive:false});
    window.addEventListener('click', e => {
        if (!consumed || !e.detail) return;
        consumed = false;
        e.preventDefault();
        e.stopImmediatePropagation();
    },true);
    const esc = value => String(value ?? '').replace(/[&<>"']/g, c =>
        ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
    async function api(url, body) {
        const response = await fetch(url, {
            method: body ? 'POST' : 'GET', body,
            headers: {'X-Requested-With':'XMLHttpRequest'}
        });
        if (!response.ok || !response.headers.get('content-type')?.includes('application/json'))
            throw new Error('Не удалось выполнить действие. Проверьте подключение и повторите.');
        return response.json();
    }
    function toast(message) {
        $('.mob-toast')?.remove();
        const notice = document.createElement('div');
        notice.className = 'mob-toast';
        notice.setAttribute('role','status');
        notice.textContent = message;
        document.body.append(notice);
        setTimeout(() => notice.remove(), 3400);
    }
    function sheet(actions, title = '') {
        const overlay = document.createElement('div');
        overlay.className = 'mob-sheet';
        overlay.innerHTML = '<div class="mob-box" role="dialog">' +
            (title ? '<strong>' + esc(title) + '</strong>' : '') + '</div>';
        const close = () => overlay.remove();
        overlay.onclick = e => { if (e.target === overlay) close(); };
        overlay.onkeydown = e => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
        for (const [label, action, danger] of [...actions, ['Отмена', close]]) {
            const button = document.createElement('button');
            button.className = 'mob-row ' + (danger ? 'mob-danger' : 'mob-action');
            button.textContent = label;
            button.onclick = () => {
                close();
                Promise.resolve().then(action).catch(e => toast(e.message));
            };
            overlay.firstChild.append(button);
        }
        document.body.append(overlay);
        $('button', overlay).focus({preventScroll:true});
    }
    function deleteLabel() {
        const head = $('#feed-header');
        const name = head && $('.fw-semibold', head)?.firstChild?.textContent.trim();
        return active() && name && head.dataset.isGroup !== '1' && head.dataset.chatType !== 'channel'
            ? 'Удалить у меня и у ' + name : 'Удалить у всех';
    }
    function focusMenu(menu, row, close) {
        consumeHold();
        const bubble = $('.bubble', row);
        if (!bubble) return;
        const copy = bubble.cloneNode(true);
        copy.inert = true;
        all('[id]',copy).forEach(n => n.removeAttribute('id'));
        all('audio,video,iframe',copy).forEach(n => n.remove());
        if ($('.media-vnote-wrap', copy)) copy.innerHTML = icon('circle-video') + ' Видеосообщение';
        const reactions = $('.menu-reactions',menu);
        const actions = document.createElement('section');
        actions.className = 'mob-menu-actions';
        const pop = document.createElement('div');
        pop.className = 'mob-focus-content' + (row.classList.contains('outgoing') ? ' outgoing' : '');
        menu.classList.add('mobile-focus');
        if (reactions) {
            pop.append(reactions);
            const more = document.createElement('button');
            more.innerHTML = icon('chevron-right');
            more.ariaLabel = 'Ещё реакции';
            more.onclick = () => reactions.classList.toggle('expanded');
            reactions.append(more);
        }
        all('.menu-divider',menu).forEach(n => n.remove());
        const del = all('.delete-msg-btn', menu);
        if (del.length && !bubble.classList.contains('deleted')) {
            const save = document.createElement('button');
            const saved = row.dataset.favorite === '1';
            save.innerHTML = icon('inbox') + (saved ? 'Убрать из избранного' : 'В избранное');
            save.onclick = async () => {
                close();
                try {
                    await api('/messages/' + row.dataset.messageId + '/favorite',
                        new URLSearchParams({favorite:saved ? '0' : '1'}));
                    row.dataset.favorite = saved ? '0' : '1';
                    toast(saved ? 'Убрано из избранного' : 'Сохранено в Synapse');
                } catch (e) { toast(e.message); }
            };
            actions.append(save);
        }
        if (del.length) {
            const ask = document.createElement('button');
            ask.className = 'danger';
            ask.innerHTML = icon('trash') + 'Удалить';
            ask.onclick = () => {
                for (const b of del) {
                    b.textContent = b.dataset.scope === 'all' ? deleteLabel() : 'Удалить у меня';
                }
                actions.replaceChildren(...del.reverse());
                reactions?.remove();
            };
            actions.append(ask);
            del.forEach(b => b.remove());
        }
        for (const n of [...menu.children]) {
            if (n.matches('.select-msg-btn')) n.lastChild.textContent = 'Выбрать';
            if (n.matches('.pin-msg-btn') && n.textContent.includes('Прикрепить')) n.lastChild.textContent = 'Закрепить';
            actions.append(n);
        }
        pop.append(copy,actions);
        menu.append(pop);
        menu.onclick = e => { if (e.target === menu || e.target === pop) close(); };
        const top = Math.max(12, Math.min(bubble.getBoundingClientRect().top - copy.offsetTop,
            innerHeight - pop.offsetHeight - 14));
        pop.style.marginTop = top + 'px';
    }
    // A scroll gesture must never flash the active row or open its menu.
    let gesture;
    const cancelHold = () => { if (gesture) clearTimeout(gesture.timer); };
    list.addEventListener('pointerdown', e => {
        cancelHold();
        const wrap = e.target.closest('.contact-row-wrap');
        if (!active() || !wrap || e.button || e.target.closest('button')) return;
        const g = gesture = {wrap, x:e.clientX, y:e.clientY, top:list.scrollTop};
        g.timer = setTimeout(() => {
            if (!g.cancelled && wrap.isConnected && g.top === list.scrollTop) {
                g.cancelled = true;
                consumeHold();
                window.openContactMenu($('.contact-kebab',wrap), wrap.dataset.contactId);
            }
        }, 520);
    });
    function cancelGesture() {
        cancelHold();
        if (gesture) gesture.cancelled = true;
    }
    list.addEventListener('pointermove', e => {
        if (gesture && Math.hypot(e.clientX-gesture.x, e.clientY-gesture.y)>8) cancelGesture();
    });
    list.addEventListener('scroll', cancelGesture, {passive:true});
    document.addEventListener('pointerup', cancelHold);
    document.addEventListener('pointercancel', cancelGesture);
    list.addEventListener('contextmenu', e => {
        if (!active()) return;
        cancelHold();
        if (e.pointerType === 'touch') consumeHold();
        if (gesture?.cancelled && e.pointerType === 'touch') {
            e.preventDefault();
            e.stopPropagation();
        }
    });
    list.addEventListener('click', e => {
        if (active() && e.detail && gesture?.cancelled && gesture.wrap.contains(e.target) && !e.target.closest('button')) {
            e.preventDefault();
            e.stopPropagation();
            gesture = null;
        }
    }, true);
    function tap(wrap, open) {
        if (column.classList.contains('mob-editing')) {
            $('.contact-kebab',wrap).click();
            return;
        }
        wrap.classList.add('mob-tapped');
        setTimeout(() => { wrap.classList.remove('mob-tapped'); open(); }, 80);
    }
    function setView(view) {
        if (view === 'list') window.__skillwoodExitSelection?.();
        column.classList.remove('mob-editing');
        if ($('#mob-edit')) $('#mob-edit').textContent = 'Изм.';
        if (view === 'feed') hideSearch();
    }
    window.mobileChats = {active, $, all, api, toast, sheet, esc, icon, focusMenu, deleteLabel, tap, setView, consumeHold};
    $('#sb-chat').onclick = () => window.deleteMobileChat($('#feed-header').dataset.contactId);
    $('#sb-share').onclick = async () => {
        const text = all('#messages-container .bubble-row.selected').map(row =>
            $('.text',row)?.textContent || $('.media-file',row)?.textContent || '').filter(Boolean).join('\n');
        if (!text) return toast('Для вложений используйте пересылку');
        try {
            if (navigator.share) await navigator.share({text});
            else { await navigator.clipboard.writeText(text); toast('Текст скопирован'); }
        } catch (e) { if (e.name !== 'AbortError') toast('Не удалось поделиться'); }
    };
    function hideSearch() {
        if (!column.classList.contains('mob-searching')) return;
        column.classList.remove('mob-searching');
        const input = $('#contact-search-input');
        if ($('#new-synapse-chat.active')) $('#new-synapse-chat').click();
        input.value = '';
        input.dispatchEvent(new Event('input'));
        input.blur();
    }
    if (!$('#mob-tabs')) return;
    let people = [], byName = true;
    function drawPeople() {
        const query = $('#mob-people input').value.trim().toLowerCase();
        const filtered = people.filter(p => p.name.toLowerCase().includes(query));
        if (byName) filtered.sort((a,b) => a.name.localeCompare(b.name,'ru'));
        else filtered.sort((a,b) => Number(!!b.presence?.online)-Number(!!a.presence?.online));
        $('#mob-directory').innerHTML = filtered.map(p =>
            '<button class="mob-person" data-person="' + p.id + '"><span class="avatar" style="background:' +
            esc(p.color) + '">' + (p.avatar ? '<img alt="" src="' + esc(p.avatar) + '">' : esc(p.name[0])) +
            '</span><span>' + esc(p.name) + (p.presence?.detail ? '<small>' + esc(p.presence.detail) + '</small>' : '') +
            '</span></button>').join('') || '<p>Нет подходящих контактов</p>';
    }
    async function section(name) {
        column.dataset.section = name;
        hideSearch();
        all('#mob-tabs button').forEach(b => b.ariaCurrent = b.dataset.section === name ? 'page' : 'false');
        $('#mob-settings').hidden = name !== 'settings';
        $('#mob-people').hidden = name !== 'people';
        if (name !== 'people') return;
        $('#mob-directory').innerHTML = '<p>Загрузка…</p>';
        try {
            people = (await api('/contacts/people.json')).people;
            drawPeople();
        } catch (e) { $('#mob-directory').textContent = e.message; }
    }
    $('#mob-people input').oninput = drawPeople;
    $('#mob-directory').onclick = e => {
        const p = people.find(p => String(p.id) === e.target.closest('button')?.dataset.person);
        if (p) window.openContactSPA(p.id, p.messenger);
    };
    $('#mob-sort').onclick = () => sheet(['По имени','Сначала в сети'].map((s,i) =>
        [s, () => { byName = !i; drawPeople(); }]), 'Сортировка');
    $('#mob-title').onclick = () => section('settings');
    $('#mob-tabs').onclick = e => {
        const b = e.target.closest('button');
        if (b) section(b.dataset.section);
    };
    $('#mob-edit').onclick = e => {
        e.currentTarget.textContent = column.classList.toggle('mob-editing') ? 'Готово' : 'Изм.';
    };
    $('#mob-search').onclick = () => {
        if (column.classList.contains('mob-searching')) return hideSearch();
        column.classList.add('mob-searching');
        $('#contact-search-input').focus();
    };
    $('#mob-add').onclick = $('#mob-compose').onclick = () => {
        sheet(['Synapse', ...(list.dataset.telegramConnected === '1' ? ['Telegram'] : [])].map(service =>
            [service, () => {
                section('chats');
                column.classList.add('mob-searching');
                window.startMobileSearch(service);
            }]), 'Новый чат');
    };
    const notifications = $('[data-global-notifications-enabled]');
    function syncSettings() {
        const enabled = list.dataset.notificationsEnabled === '1';
        $('#mob-alerts').setAttribute('aria-pressed',String(enabled));
        $('#mob-theme small').textContent = document.documentElement.dataset.bsTheme === 'dark' ? 'Тёмная' : 'Светлая';
    }
    $('#mob-alerts').onclick = () => notifications.click();
    $('#mob-theme').onclick = () => $('[data-contacts-theme-toggle]').click();
    new MutationObserver(syncSettings).observe(list, {attributeFilter:['data-notifications-enabled']});
    new MutationObserver(syncSettings).observe(document.documentElement, {attributeFilter:['data-bs-theme']});
    syncSettings();
    $('#mob-language').onchange = async e => {
        try { await api('/home/lang', new URLSearchParams({lang:e.target.value})); }
        catch (error) { toast(error.message); }
    };
    $('#mob-photo').onclick = () => $('#mob-photo-file').click();
    $('#mob-photo-file').onchange = async e => {
        const file = e.target.files[0];
        if (!file) return;
        if (file.size > 5242880 || !/^image\/(png|jpeg|webp)$/.test(file.type)) return toast('Выберите JPG, PNG или WebP до 5 МБ');
        const body = new FormData();
        body.set('avatar',file);
        try {
            await api('/home/avatar',body);
            all('#mob-title .avatar,.mob-identity .avatar').forEach(a => a.innerHTML = '<img alt="" src="/home/avatar?v=' + Date.now() + '">');
        } catch (error) { toast(error.message); }
    };
    function unread() {
        const n = all('.contact-row-wrap',list).filter(r => r.dataset.muted !== '1' && Number(r.dataset.unreadCount)>0).length;
        const badge = $('#mob-tabs b');
        badge.hidden = !n;
        badge.textContent = n;
    }
    new MutationObserver(unread).observe(list,{childList:true,subtree:true,attributeFilter:['data-muted','data-unread-count']});
    unread();
})();
