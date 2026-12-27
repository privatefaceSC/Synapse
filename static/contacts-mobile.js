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
    function previewMessage(row, bubble) {
        const album = row.closest('.media-album');
        const copy = album ? document.createElement('div') : bubble.cloneNode(true);
        let source = row;
        if (album) {
            copy.className = 'bubble media-card';
            const grid = $('.media-album-grid', album).cloneNode(false);
            // Keep the gallery layout without cloning live message IDs or hidden captions.
            for (const cell of all('.bubble-row', album)) {
                const media = $('.media-img,.media-video-wrap,.media-remote-wrap',cell);
                if (media) grid.append(media.cloneNode(true));
            }
            const context = $('.media-album-context',album);
            if (context) copy.append(...Array.from(context.children, n => n.cloneNode(true)));
            copy.append(grid);
            const footer = $('.media-album-footer', album);
            if (footer) copy.append(...Array.from(footer.children, n => n.cloneNode(true)));
            source = all('.bubble-row',album).find(cell =>
                $('.bubble > .text',cell)?.textContent.trim()) || row;
        }
        copy.classList.add('mob-preview');
        all('[id]',copy).forEach(n => n.removeAttribute('id'));
        all('audio,iframe',copy).forEach(n => n.remove());
        all('video',copy).forEach(n => {
            n.removeAttribute('autoplay');
            n.preload = 'metadata';
            n.muted = true;
        });
        for (const child of copy.children) child.inert = !child.matches('.text');
        all('.text a',copy).forEach(n => n.removeAttribute('href'));
        copy.addEventListener('click', e => e.stopPropagation());
        return {copy, source};
    }
    function enableQuote(menu, copy, source, actions, close) {
        const body = $(':scope > .text',copy);
        if (!body) return;
        const copyButton = $('.copy-btn',actions);
        copyButton.lastChild.textContent = 'Скопировать';
        const toolbar = document.createElement('div');
        toolbar.className = 'mob-fragment';
        toolbar.hidden = true;
        toolbar.innerHTML = '<button type="button">Скопировать</button>';
        toolbar.firstChild.onclick = () => copyButton.click();
        if ($('.reply-msg-btn',actions)) {
            const quote = document.createElement('button');
            quote.type = 'button';
            quote.textContent = 'Цитировать';
            quote.onclick = () => {
                const fragment = menu.selectedText;
                if (!fragment) return;
                if ([...fragment].length > 1024) return toast('Выберите до 1024 символов для цитаты');
                const author = source.classList.contains('outgoing') ? 'Вы' : source.dataset.author;
                close();
                window.__skillwoodSetReply(source.dataset.messageId, author, fragment, true);
            };
            toolbar.append(quote);
        }
        actions.before(toolbar);
        // Let iOS handle word selection and its native drag handles only in the preview.
        const sync = () => {
            const s = getSelection();
            const inside = s && !s.isCollapsed && body.contains(s.anchorNode) && body.contains(s.focusNode);
            menu.selectedText = inside ? s.getRangeAt(0).toString() : '';
            toolbar.hidden = !menu.selectedText.trim();
        };
        // Some WebViews report a stationary hold as a click without selecting a word.
        // Leave an existing native selection (including a handle drag) alone.
        let press;
        body.addEventListener('pointerdown', e => {
            press = {at:e.timeStamp, x:e.clientX, y:e.clientY};
        });
        body.addEventListener('pointercancel', () => { press = null; });
        body.addEventListener('click', e => {
            if (!press || e.timeStamp - press.at < 500 || !getSelection()?.isCollapsed ||
                Math.hypot(e.clientX - press.x,e.clientY - press.y) > 10) return;
            const pos = document.caretPositionFromPoint?.(press.x,press.y);
            const range = pos ? document.createRange() : document.caretRangeFromPoint?.(press.x,press.y);
            if (pos) range.setStart(pos.offsetNode,pos.offset);
            const node = range?.startContainer;
            if (!node || node.nodeType !== Node.TEXT_NODE || !body.contains(node)) return;
            const offset = range.startOffset;
            const word = [...node.data.matchAll(/\S+/gu)].find(m =>
                m.index <= offset && m.index + m[0].length >= offset);
            if (word) getSelection().setBaseAndExtent(node,word.index,node,word.index + word[0].length);
        });
        for (const el of [copyButton,toolbar]) {
            el.addEventListener('pointerdown', e => e.preventDefault());
            el.addEventListener('mousedown', e => e.preventDefault());
        }
        document.addEventListener('selectionchange', sync);
        menu.releaseSelection = () => {
            document.removeEventListener('selectionchange', sync);
            if (body.contains(getSelection()?.anchorNode)) getSelection().removeAllRanges();
        };
    }
    function focusMenu(menu, row, close) {
        consumeHold();
        const bubble = $('.bubble', row);
        if (!bubble) return;
        const {copy,source} = previewMessage(row,bubble);
        const reactions = $('.menu-reactions',menu);
        const actions = document.createElement('section');
        actions.className = 'mob-menu-actions';
        const pop = document.createElement('div');
        pop.className = 'mob-focus-content' + (row.classList.contains('outgoing') ? ' outgoing' : '');
        menu.classList.add('mobile-focus');
        if (reactions) {
            pop.append(reactions);
            window.mobileChats.mountReactions(menu, pop, reactions, row);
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
        enableQuote(menu,copy,source,actions,close);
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
        if (column.classList.contains('mob-editing')) cancelHold();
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
            window.mobileChats.selection?.toggle(wrap);
            return;
        }
        wrap.classList.add('mob-tapped');
        setTimeout(() => { wrap.classList.remove('mob-tapped'); open(); }, 80);
    }
    function setView(view) {
        if (view === 'list') window.__skillwoodExitSelection?.();
        window.mobileChats.selection?.exit();
        if (view === 'feed') hideSearch();
    }
    window.mobileChats = {active, $, all, api, toast, sheet, esc, icon, focusMenu, deleteLabel, tap, setView, consumeHold};
    // One gesture owns the whole header. The archive row and stories follow
    // the same progress even when one of the two is unavailable.
    let pullStart, progress = 0, lastTop = 0;
    function reveal(value) {
        progress = Math.max(0, Math.min(1, value));
        column.style.setProperty('--mob-pull', String(progress));
        column.classList.toggle('mob-expanded', progress > 0);
        if (progress) column.classList.remove('mob-fold-search');
    }
    window.mobileChats.reveal = reveal;
    list.addEventListener('touchstart', event => {
        pullStart = null;
        if (!active() || list.scrollTop > 1 || event.touches.length !== 1 ||
            column.matches('.mob-searching,.mob-editing') || !$('#mob-head')) return;
        const {clientX:x,clientY:y} = event.touches[0];
        pullStart = {x,y,progress};
    }, {passive:true});
    list.addEventListener('touchmove', event => {
        if (!pullStart || event.touches.length !== 1) return;
        const dx = event.touches[0].clientX - pullStart.x;
        const dy = event.touches[0].clientY - pullStart.y;
        if (!pullStart.dragging) {
            if (Math.max(Math.abs(dx), Math.abs(dy)) < 6) return;
            if (Math.abs(dx) >= Math.abs(dy) || (dy < 0 && !progress)) {
                pullStart = null;
                return;
            }
            pullStart.dragging = true;
            column.classList.add('mob-pulling');
            cancelGesture();
        }
        if (event.cancelable) event.preventDefault();
        reveal(pullStart.progress + dy / 105);
    }, {passive:false});
    function endPull(event) {
        if (pullStart?.dragging) {
            column.classList.remove('mob-pulling');
            reveal(event.type === 'touchcancel' ? pullStart.progress : Number(progress >= .45));
        }
        pullStart = null;
    }
    list.addEventListener('touchend', endPull);
    list.addEventListener('touchcancel', endPull);
    list.addEventListener('scroll', () => {
        if (!active() || pullStart?.dragging || column.matches('.mob-searching,.mob-editing')) return;
        const y = Math.max(0, list.scrollTop);
        if (y > 5 && progress) reveal(0);
        if (y === 0 || lastTop - y > 7) column.classList.remove('mob-fold-search');
        else if (y > 20 && y - lastTop > 7) column.classList.add('mob-fold-search');
        if (!y || Math.abs(y - lastTop) > 7) lastTop = y;
    }, {passive:true});
    list.addEventListener('wheel', event => {
        if (active() && $('#mob-head') && list.scrollTop <= 0 && event.deltaY < -8 &&
            !column.matches('.mob-editing,.mob-searching')) reveal(1);
    }, {passive:true});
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
    window.mobileChats.hideSearch = hideSearch;
    const tabs = $('#mob-tabs');
    if (!tabs) return;
    const sections = all('button[data-section]', tabs);
    const chatPanels = all(':scope > :is(#mob-head,#mob-stories,.contact-search,#messenger-folders,.chat-list-stage)', column);
    function syncChatPanels() {
        const covered = active() && column.dataset.section !== 'chats';
        for (const panel of chatPanels) panel.toggleAttribute('inert', covered);
    }
    column.dataset.section = 'chats';
    narrow.addEventListener('change', syncChatPanels);
    let people = [], byName = true, loadingPeople = false, peopleLoaded = false;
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
    async function section(button) {
        const name = button.dataset.section;
        const current = sections.find(b => b.dataset.section === column.dataset.section);
        if (button === current || column.matches('.mob-editing,.mob-searching')) return;
        tabs.dataset.direction = sections.indexOf(button) < sections.indexOf(current) ? 'left' : 'right';
        column.dataset.section = name;
        current.removeAttribute('aria-current');
        button.setAttribute('aria-current', 'page');
        $('#mob-settings').toggleAttribute('inert', name !== 'settings');
        $('#mob-people').toggleAttribute('inert', name !== 'people');
        syncChatPanels();
        if (name !== 'people' || loadingPeople) return;
        // Keep the existing rows and scroll range during background refreshes.
        loadingPeople = true;
        if (!peopleLoaded) $('#mob-directory').innerHTML = '<p>Загрузка…</p>';
        try {
            people = (await api('/contacts/people.json')).people;
            drawPeople();
            peopleLoaded = true;
        } catch (e) {
            if (!peopleLoaded) $('#mob-directory').textContent = e.message;
        } finally { loadingPeople = false; }
    }
    $('#mob-people input').oninput = drawPeople;
    $('#mob-directory').onclick = e => {
        const p = people.find(p => String(p.id) === e.target.closest('button')?.dataset.person);
        if (p) window.mobileChats.openPerson(p);
    };
    $('#mob-sort').onclick = () => sheet(['По имени','Сначала в сети'].map((s,i) =>
        [s, () => { byName = !i; drawPeople(); }]), 'Сортировка');
    tabs.onclick = e => {
        const b = e.target.closest('button[data-section]');
        if (b) section(b);
    };
    window.mobileChats.openPerson = (person, service, open = window.openContactSPA) => {
        const services = service ? [service] : Object.keys(person.services);
        if (services.length === 1) return open(person.id, services[0]);
        sheet(services.map(name => [name, () => open(person.id, name)]), person.name);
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
            all('.mob-identity .avatar').forEach(a => a.innerHTML = '<img alt="" src="/home/avatar?v=' + Date.now() + '">');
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
