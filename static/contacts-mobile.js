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
    async function api(url, body, signal) {
        const response = await fetch(url, {
            method: body ? 'POST' : 'GET', body, signal,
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
        const photo = !album && $(':scope > .media-img', bubble);
        if (photo) {
            const preview = $(':scope > .media-img', copy);
            preview.loading = 'eager';
            if (photo.naturalHeight) {
                preview.style.setProperty('--photo-ratio', photo.naturalWidth + ' / ' + photo.naturalHeight);
            }
        }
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
            const selection = getSelection();
            if (selection?.rangeCount && selection.getRangeAt(0).intersectsNode(menu))
                selection.removeAllRanges();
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
        const g = gesture = {wrap, id:wrap.dataset.contactId, x:e.clientX, y:e.clientY, top:list.scrollTop};
        g.timer = setTimeout(() => {
            // Polling may replace a row during the hold. Only continue when
            // the same chat is still underneath the finger afterwards.
            const current = document.elementFromPoint(g.x,g.y)?.closest('.contact-row-wrap');
            if (!g.cancelled && current?.dataset.contactId === g.id &&
                current.isConnected && g.top === list.scrollTop) {
                g.wrap = current;
                g.cancelled = true;
                consumeHold();
                window.openContactMenu($('.contact-kebab',current), g.id);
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
        const mode = list.dataset.archiveMode;
        wrap.classList.add('mob-tapped');
        setTimeout(() => {
            wrap.classList.remove('mob-tapped');
            if (list.dataset.archiveMode === mode) open();
        }, 80);
    }
    function setView(view) {
        if (view === 'list') window.__skillwoodExitSelection?.();
        window.mobileChats.selection?.exit();
        if (view === 'feed') hideSearch();
    }
    // The full-screen phone routes become compact dialogs on wide screens.
    // Keep the list and the composer in place behind them, including drafts.
    function dialogBackdrop(panel, dismiss) {
        const shade = document.createElement('div');
        shade.className = 'desk-shade';
        shade.onclick = dismiss;
        panel.before(shade);
        const previous = document.activeElement;
        const shell = $('#contacts-shell');
        const menu = $('[data-contacts-menu-btn]');
        function sync() {
            shell.inert = menu.inert = !active();
            if (!active()) {
                panel.setAttribute('role','dialog');
                panel.setAttribute('aria-modal','true');
                panel.tabIndex = -1;
                if (!panel.contains(document.activeElement)) panel.focus({preventScroll:true});
            }
        }
        sync();
        narrow.addEventListener('change', sync);
        return () => {
            narrow.removeEventListener('change', sync);
            shade.remove();
            if (!shell.inert) return;
            shell.inert = menu.inert = false;
            if (previous?.isConnected) previous.focus({preventScroll:true});
        };
    }
    window.mobileChats = {active, $, all, api, toast, sheet, esc, icon, focusMenu, deleteLabel, tap, setView, consumeHold, dialogBackdrop};
    // Let the browser scroll up, including inertia. A matching top inset in the
    // list keeps each pixel of header collapse from moving the rows twice.
    const ribbon = $('#mob-stories'), title = $('#mob-title'), archive = $('#mob-archive');
    const searchBar = $('.contact-search',column);
    const messengerBar = $('#messenger-folders'), folderBar = $('#chat-folder-bar');
    const storyHeight = 94, searchHeight = 54, archiveHeight = 78;
    const clamp = (n, max) => Math.min(max, Math.max(0, n));
    function storyDistance(distance) {
        if (ribbon.hidden) return 0;
        const extra = Math.max(0, distance - storyHeight);
        return Math.min(distance,storyHeight) + 38 * extra / (extra + 70);
    }
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    let pullStart, stories = 0, archived = 0, settle, cleanup, passed = 0, lastY = -1;
    function folderHeights() {
        const rail = folderBar && !folderBar.hidden ? 43 : 0;
        return {rail, messenger: messengerBar && messengerBar.childElementCount ? 43 + (rail ? 0 : 4) : 0};
    }
    function layoutHeader(y) {
        const {messenger, rail} = folderHeights();
        const story = clamp(stories - y,stories);
        const search = clamp(stories + searchHeight - y,searchHeight);
        const messengerVisible = clamp(stories + searchHeight + messenger - y,messenger);
        const railVisible = clamp(stories + searchHeight + messenger + rail - y,rail);
        const row = clamp(stories + searchHeight + messenger + rail + archived - y,archived);
        if (title) {
            const progress = clamp(story / storyHeight,1);
            ribbon.style.setProperty('--mob-pull',progress);
            title.style.setProperty('--mob-pull',progress);
            ribbon.style.setProperty('--stretch',Math.max(0,story - storyHeight) + 'px');
            column.classList.toggle('mob-expanded', story > 0);
            column.classList.toggle('mob-archive-open', row > 0);
            archive.style.setProperty('--archive-shift', (row - archiveHeight) + 'px');
        }
        searchBar.style.setProperty('--shown',search / searchHeight);
        messengerBar?.style.setProperty('--folder-open', messenger ? messengerVisible / messenger : 1);
        folderBar?.style.setProperty('--folder-open', rail ? railVisible / rail : 1);
        column.classList.toggle('mob-fold-search',search === 0);
        list.style.setProperty('--header-inset', (stories + searchHeight + messenger + rail + archived) + 'px');
        list.style.setProperty('--header-visible', (story + search + messengerVisible + railVisible + row) + 'px');
        lastY = y;
    }
    // Reclaim the space for dismissed rows only once momentum has ended.
    // Keep the first visible chat at the same physical position.
    function forgetPassed() {
        if (!passed) return;
        const y = Math.max(0,list.scrollTop - passed);
        if (passed > stories) archived = 0;
        stories = passed = 0;
        layoutHeader(y);
        list.scrollTop = y;
    }
    const headerPaused = () => column.matches('.mob-searching,.mob-editing,.d-none');
    function scrollHeader() {
        if (!active() || headerPaused()) return;
        // WebKit can report an elastic negative offset while our own pull
        // gesture is already revealing the stories and the archive.
        if (list.scrollTop < 0) list.scrollTop = 0;
        if (pullStart?.dragging) return;
        const y = Math.max(0,list.scrollTop);
        if (y === lastY) return;
        if (passed && y < lastY) return forgetPassed();
        const {messenger, rail} = folderHeights();
        if (y >= stories + searchHeight + messenger + rail + archived) passed = stories + archived;
        else if (y >= stories) passed = stories;
        if (passed && !('onscrollend' in list)) {
            clearTimeout(cleanup);
            cleanup = setTimeout(forgetPassed,180);
        }
        if (Math.min(y,lastY) < stories + searchHeight + messenger + rail + archived) layoutHeader(y);
        else lastY = y;
    }
    list.addEventListener('scroll', scrollHeader,{passive:true});
    list.addEventListener('scrollend',forgetPassed);
    let foldersFrame = 0;
    const syncFolders = () => {
        if (foldersFrame) return;
        foldersFrame = requestAnimationFrame(() => {
            foldersFrame = 0;
            if (active() && !headerPaused()) layoutHeader(Math.max(0,list.scrollTop));
        });
    };
    if (messengerBar) new MutationObserver(syncFolders).observe(messengerBar, {childList:true});
    if (folderBar) new MutationObserver(syncFolders).observe(folderBar, {attributeFilter:['hidden']});
    syncFolders();
    // Editing, searching and opening a chat may clamp scrollTop while the
    // header is paused. Resync before painting the list on return.
    let paused = headerPaused();
    new MutationObserver(() => {
        const wasPaused = paused;
        paused = headerPaused();
        if (wasPaused && !paused) scrollHeader();
    }).observe(column, {attributeFilter:['class']});
    window.addEventListener('pageshow', scrollHeader);
    function snap(toStory,toArchive) {
        cancelAnimationFrame(settle);
        const start = performance.now(), fromStory = stories, fromArchive = archived;
        function step(now) {
            const time = reduced.matches ? 1 : clamp((now-start) / 235,1);
            const t = 1 - (1-time) ** 3;
            stories = fromStory + (toStory - fromStory) * t;
            archived = fromArchive + (toArchive - fromArchive) * t;
            layoutHeader(Math.max(0,list.scrollTop));
            if (time < 1) settle = requestAnimationFrame(step);
        }
        settle = requestAnimationFrame(step);
    }
    window.mobileChats.reveal = value => {
        forgetPassed();
        if (value) list.scrollTop = 0;
        snap(value && !ribbon.hidden ? storyHeight : 0, archived);
    };
    window.mobileChats.resetHeader = () => {
        cancelAnimationFrame(settle);
        clearTimeout(cleanup);
        pullStart = null;
        column.classList.remove('mob-pulling');
        stories = archived = passed = 0;
        list.scrollTop = 0;
        layoutHeader(0);
    };
    // Stories can expire or disappear on refresh while the strip is open.
    if (title) new MutationObserver(() => {
        if (!ribbon.hidden) return;
        cancelAnimationFrame(settle);
        const y = Math.max(0,list.scrollTop - stories);
        stories = passed = 0;
        layoutHeader(y);
        list.scrollTop = y;
    }).observe(ribbon, {attributeFilter:['hidden']});
    narrow.addEventListener('change', () => {
        if (active()) layoutHeader(Math.max(0,list.scrollTop));
    });
    list.addEventListener('touchstart', event => {
        if (pullStart?.dragging) endPull({type:'touchcancel'});
        pullStart = null;
        if (!active() || !title || archive.hidden || event.touches.length !== 1 ||
            column.matches('.mob-searching,.mob-editing')) return;
        forgetPassed();
        if (list.scrollTop > 1) return;
        const {clientX:x,clientY:y} = event.touches[0];
        // Map the current header to one continuous pull distance.  In
        // particular, a second pull from an open archive must start from the
        // open position instead of jumping back to the story-only threshold.
        const threshold = ribbon.hidden ? 64 : storyHeight + 86;
        const stretch = Math.max(0, stories - storyHeight);
        const extra = stretch >= 38 ? 10000 : 70 * stretch / (38 - stretch);
        const distance = archived > 0
            ? threshold + 60 * archived / archiveHeight
            : Math.min(stories, storyHeight) + extra;
        pullStart = {x,y,stories,archived,distance};
    }, {passive:true});
    list.addEventListener('touchmove', event => {
        if (!pullStart || event.touches.length !== 1) return;
        const dx = event.touches[0].clientX - pullStart.x;
        const dy = event.touches[0].clientY - pullStart.y;
        if (!pullStart.dragging) {
            if (Math.max(Math.abs(dx), Math.abs(dy)) < 6) return;
            if (Math.abs(dx) >= Math.abs(dy) || dy < 0 || !event.cancelable) {
                pullStart = null;
                return;
            }
            pullStart.dragging = true;
            cancelAnimationFrame(settle);
            column.classList.add('mob-pulling');
            cancelGesture();
        }
        if (event.cancelable) event.preventDefault();
        // A single distance drives both expansion and reversal.  This avoids
        // snapping the archive fully open when the finger reverses mid-pull.
        const rawDistance = pullStart.distance + dy - 6;
        const distance = Math.max(0,rawDistance);
        const threshold = ribbon.hidden ? 64 : storyHeight + 86;
        archived = archiveHeight * clamp((distance-threshold) / 60,1);
        stories = storyDistance(distance);
        if (pullStart.archived > 0) {
            // Settling returns the strip to its normal height even while the
            // archive stays open. Preserve that exact height on the next pull.
            const offset = pullStart.stories - storyDistance(pullStart.distance);
            stories += offset * clamp(archived / pullStart.archived,1);
        }
        const y = Math.max(0,-rawDistance);
        layoutHeader(y);
        if (list.scrollTop !== y) list.scrollTop = y;
    }, {passive:false});
    function endPull(event) {
        if (pullStart?.dragging) {
            column.classList.remove('mob-pulling');
            if (event.type === 'touchcancel') {
                list.scrollTop = 0;
                snap(pullStart.stories,pullStart.archived);
            }
            else snap(stories >= storyHeight * .58 ? storyHeight : 0,
                      archived >= archiveHeight * .5 ? archiveHeight : 0);
        }
        pullStart = null;
    }
    list.addEventListener('touchend', endPull);
    list.addEventListener('touchcancel', endPull);
    list.addEventListener('wheel', event => {
        if (active() && title && !archive.hidden && list.scrollTop <= 0 && event.deltaY < -8 &&
            !column.matches('.mob-editing,.mob-searching')) {
            if (ribbon.hidden || stories >= storyHeight) snap(stories,archiveHeight);
            else snap(storyHeight,archived);
        }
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
        const covered = column.dataset.section !== 'chats';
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
    // On wide screens settings are a drawer over both panes, rather than a
    // replacement for the chat list. Move the existing node only while open so
    // the same controls and event handlers serve both layouts.
    const settingsPanel = $('#mob-settings');
    const settingsClose = $('#desk-settings-close');
    const settingsTitle = $('#desk-settings-title');
    const synapseProfile = $('#desk-synapse-profile');
    const telegramProfile = $('#mob-telegram');
    const menuButton = $('[data-contacts-menu-btn]');
    const shell = $('#contacts-shell');
    let desktopSettings = null;
    function finishDesktopSettings(state, restoreFocus) {
        if (desktopSettings !== state) return;
        if (state.timer) clearTimeout(state.timer);
        desktopSettings = null;
        document.removeEventListener('keydown', settingsKeys, true);
        state.backdrop.remove();
        settingsPanel.classList.remove('desk-settings-panel', 'desk-settings-closing');
        settingsPanel.removeAttribute('role');
        settingsPanel.removeAttribute('aria-modal');
        settingsPanel.removeAttribute('aria-labelledby');
        if (state.tabIndex === null) settingsPanel.removeAttribute('tabindex');
        else settingsPanel.setAttribute('tabindex', state.tabIndex);
        settingsPanel.toggleAttribute('inert', state.panelInert);
        settingsClose.hidden = settingsTitle.hidden = synapseProfile.hidden = true;
        if (state.telegramPlaceholder) {
            state.telegramPlaceholder.replaceWith(telegramProfile);
            state.telegramBox.hidden = state.telegramBoxHidden;
        }
        state.placeholder.replaceWith(settingsPanel);
        shell.inert = state.shellInert;
        if (menuButton) {
            menuButton.inert = state.menuInert;
            menuButton.setAttribute('aria-expanded', 'false');
        }
        if (restoreFocus && state.focus?.isConnected && !state.focus.closest('[inert]')) {
            state.focus.focus({preventScroll:true});
        }
    }
    function closeDesktopSettings(restoreFocus = true, immediate = false) {
        const state = desktopSettings;
        if (!state) return;
        if (immediate || matchMedia('(prefers-reduced-motion: reduce)').matches) {
            finishDesktopSettings(state, restoreFocus);
            return;
        }
        if (state.closing) return;
        state.closing = true;
        settingsPanel.classList.add('desk-settings-closing');
        state.backdrop.classList.add('desk-settings-closing');
        state.timer = setTimeout(() => finishDesktopSettings(state, restoreFocus), 180);
    }
    function settingsKeys(event) {
        const state = desktopSettings;
        if (!state) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            event.stopImmediatePropagation();
            closeDesktopSettings();
            return;
        }
        if (event.key !== 'Tab') return;
        const focusable = all('a[href],button:not([disabled]),select:not([disabled]),input:not([disabled]),[tabindex]:not([tabindex="-1"])', settingsPanel)
            .filter(node => !node.hidden && node.getClientRects().length);
        if (!focusable.length) { event.preventDefault(); settingsPanel.focus(); return; }
        const index = focusable.indexOf(document.activeElement);
        if (event.shiftKey && index <= 0) {
            event.preventDefault(); focusable[focusable.length - 1].focus();
        } else if (!event.shiftKey && (index < 0 || index === focusable.length - 1)) {
            event.preventDefault(); focusable[0].focus();
        }
    }
    function openDesktopSettings(trigger) {
        if (active() || desktopSettings || !settingsPanel || !shell) return;
        const placeholder = document.createComment('desktop settings position');
        settingsPanel.before(placeholder);
        const backdrop = document.createElement('div');
        backdrop.className = 'desk-settings-backdrop';
        backdrop.setAttribute('aria-hidden', 'true');
        const telegramBox = telegramProfile?.parentElement;
        const telegramConnect = $('a[href="/telegram"]', settingsPanel);
        let telegramPlaceholder = null;
        if (telegramBox && telegramConnect) {
            telegramPlaceholder = document.createComment('telegram profile position');
            telegramProfile.before(telegramPlaceholder);
        }
        const state = desktopSettings = {
            placeholder, backdrop, focus:trigger || document.activeElement,
            shellInert:shell.inert, menuInert:!!menuButton?.inert,
            panelInert:settingsPanel.hasAttribute('inert'), tabIndex:settingsPanel.getAttribute('tabindex'),
            telegramPlaceholder, telegramBox, telegramBoxHidden:!!telegramBox?.hidden,
            timer:0, closing:false,
        };
        if (telegramPlaceholder) { telegramConnect.before(telegramProfile); telegramBox.hidden = true; }
        document.body.append(backdrop, settingsPanel);
        settingsPanel.classList.add('desk-settings-panel');
        settingsPanel.inert = false;
        settingsPanel.setAttribute('role','dialog');
        settingsPanel.setAttribute('aria-modal','true');
        settingsPanel.setAttribute('aria-labelledby','desk-settings-title');
        settingsPanel.tabIndex = -1;
        settingsClose.hidden = settingsTitle.hidden = synapseProfile.hidden = false;
        shell.inert = true;
        if (menuButton) { menuButton.inert = true; menuButton.setAttribute('aria-expanded', 'true'); }
        backdrop.addEventListener('click', () => closeDesktopSettings());
        document.addEventListener('keydown', settingsKeys, true);
        settingsClose.focus({preventScroll:true});
    }
    if (menuButton) menuButton.addEventListener('click', event => {
        if (active()) return;
        event.preventDefault(); event.stopImmediatePropagation();
        openDesktopSettings(menuButton);
    }, true);
    tabs.addEventListener('click', event => {
        const button = event.target.closest('button[data-section="settings"]');
        if (active() || !button) return;
        event.preventDefault(); event.stopImmediatePropagation();
        openDesktopSettings(button);
    }, true);
    settingsClose?.addEventListener('click', () => closeDesktopSettings());
    synapseProfile?.addEventListener('click', () => $('.mob-identity', settingsPanel)?.click());
    settingsPanel?.addEventListener('click', event => {
        // The existing profile layer is a separate dialog. Dismiss this drawer
        // before opening it so its backdrop and focus handling remain correct.
        if (desktopSettings && event.target.closest('.mob-identity,.mob-edit,#mob-telegram')) {
            closeDesktopSettings(false, true);
        }
    }, true);
    column.addEventListener('synapse:archive-change', () => closeDesktopSettings(false, true));
    window.addEventListener('pagehide', () => closeDesktopSettings(false, true));
    narrow.addEventListener('change', () => {
        if (active() && desktopSettings) {
            closeDesktopSettings(false, true);
            section(sections.find(button => button.dataset.section === 'settings'));
        } else if (!active() && column.dataset.section === 'settings') {
            section(sections.find(button => button.dataset.section === 'chats'));
            openDesktopSettings(menuButton);
        }
    });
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
    function syncSettings() {
        const enabled = list.dataset.notificationsEnabled === '1';
        $('#mob-alerts').setAttribute('aria-pressed',String(enabled));
        $('#mob-theme small').textContent = document.documentElement.dataset.bsTheme === 'dark' ? 'Тёмная' : 'Светлая';
    }
    $('#mob-theme').onclick = () => {
        const root = document.documentElement;
        const next = root.dataset.bsTheme === 'dark' ? 'light' : 'dark';
        root.setAttribute('data-bs-theme', next);
        try { localStorage.setItem('theme', next); } catch (_) {}
    };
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
