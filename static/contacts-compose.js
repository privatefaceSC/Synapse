/* The picker overlays the current list so its folder, search and scroll position survive. */
(() => {
    'use strict';
    const { $, api, icon, esc, sheet, toast, openPerson } = window.mobileChats;
    if (!$('#mob-compose')) return;
    const actions = {
        group: ['Создать группу', icon('users')],
        contact: ['Создать контакт', '<svg class="ui-icon" viewBox="0 0 24 24" aria-hidden="true"><circle cx="13" cy="7" r="4"/><path d="M7 15c4-3 14-2 14 5h-9M5 15v7M1.5 18.5h7"/></svg>'],
        channel: ['Создать канал', '<svg class="ui-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 8h4l8-5v17l-8-5H5a3.5 3.5 0 0 1 0-7ZM5 15l1 5a1.5 1.5 0 0 0 3 0v-5M20 8l2-1M20 11.5h3M20 15l2 1"/></svg>']
    };
    function compose(event) {
        const trigger = event.currentTarget;
        const service = $('#messenger-folders .mf-btn.active')?.dataset.folder || '';
        const telegram = (!service || service === 'Telegram') && $('#contact-list').dataset.telegramConnected === '1';
        const synapse = !service || service === 'Synapse';
        const kinds = telegram ? ['group','contact','channel'] : synapse ? ['contact'] : [];
        const screen = document.createElement('section');
        screen.className = 'mobile-only mob-compose-page';
        screen.setAttribute('role','dialog');
        screen.setAttribute('aria-modal','true');
        screen.setAttribute('aria-labelledby','mob-compose-title');
        screen.innerHTML = `
            <header>
                <button class="mob-glass" data-sort aria-label="Сортировка"><svg class="ui-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 6h20M5 12h14M8 18h8"/></svg></button>
                <strong id="mob-compose-title">Написать сообщение</strong>
                <button class="mob-glass" data-close aria-label="Закрыть">${icon('close')}</button>
            </header>
            <label>${icon('search')}<input type="search" autocomplete="off" autocapitalize="off" placeholder="Поиск" aria-label="Поиск контактов"></label>
            <div class="mob-compose-list">
                <div data-actions>${kinds.map(kind => `<button class="mob-person mob-action" data-kind="${kind}">${actions[kind][1]}<span>${actions[kind][0]}</span></button>`).join('')}</div>
                <div data-local></div><div data-remote></div><p role="status">Загрузка…</p>
            </div>
            <form hidden></form>`;
        document.body.append(screen);
        const restore = window.mobileChats.dialogBackdrop(screen, dismiss);
        const search = $('input',screen), form = $('form',screen);
        const list = $('.mob-compose-list',screen), title = $('strong',screen);
        const sort = $('[data-sort]',screen), close = $('[data-close]',screen);
        const local = $('[data-local]',screen), remote = $('[data-remote]',screen);
        const status = $('p',screen), options = $('[data-actions]',screen);
        const motion = !matchMedia('(prefers-reduced-motion: reduce)').matches;
        const slide = window.mobileChats.active()
            ? [{transform:'translateY(100%)'}, {transform:'translateY(0)'}]
            : [{transform:'translateY(10px) scale(.98)', opacity:0}, {transform:'none', opacity:1}];
        if (motion) screen.animate(slide, {duration:280, easing:'cubic-bezier(.2,.8,.25,1)'});
        close.focus({preventScroll:true});
        let people, timer, version = 0, byName = false, adding = false, busy = false;
        function dismiss() {
            if (screen.inert) return;
            ++version;
            clearTimeout(timer);
            screen.inert = true;
            restore();
            trigger.focus({preventScroll:true});
            if (motion) screen.animate(slide, {duration:190, direction:'reverse', easing:'ease-out'})
                .onfinish = () => screen.remove();
            else screen.remove();
        }
        function open(id, messenger) {
            if (!screen.isConnected || screen.inert) return;
            dismiss();
            window.openContactSPA(id, messenger);
        }
        async function start(messenger, path, body) {
            if (busy) return;
            busy = true;
            screen.setAttribute('aria-busy','true');
            try {
                const result = await api(path, new URLSearchParams(body));
                if (!result.contact_id) throw new Error('Не удалось открыть чат');
                open(result.contact_id, messenger);
                window.refreshContactsNow?.();
            } catch (error) {
                toast(error.message);
            } finally {
                busy = false;
                screen.removeAttribute('aria-busy');
            }
        }
        function row(parent, name, avatar, color, detail, online, choose) {
            const button = document.createElement('button');
            button.className = 'mob-person';
            button.innerHTML = `<span class="avatar">${avatar ? `<img alt="" loading="lazy" src="${esc(avatar)}">` : esc(Array.from(name)[0])}</span>
                <span>${esc(name)}<small class="${online ? 'online' : ''}">${esc(detail)}</small></span>`;
            button.firstChild.style.background = color || 'var(--blue)';
            button.onclick = choose;
            parent.append(button);
        }
        function draw() {
            clearTimeout(timer);
            const token = ++version;
            const q = search.value.trim().replace(/^@/,'').toLowerCase();
            local.replaceChildren();
            remote.replaceChildren();
            options.hidden = !!search.value || adding;
            list.scrollTop = 0;
            const scope = adding ? 'Synapse' : service;
            const visible = (people || []).filter(p => (!scope || p.services[scope]) && p.name.toLowerCase().includes(q));
            const presence = p => scope ? p.services[scope].presence : p.presence;
            visible.sort((a,b) => (!byName && Number(!!presence(b)?.online) - Number(!!presence(a)?.online))
                || a.name.localeCompare(b.name,'ru'));
            for (const p of visible) {
                const state = presence(p);
                const names = Object.keys(p.services);
                const detail = !scope && names.length > 1 ? names.join(' · ') : state?.detail || scope || p.messenger;
                row(local, p.name, p.avatar, p.color, detail, !!state?.online, () => openPerson(p,scope,open));
            }
            const sources = [];
            if (synapse && q) sources.push('Synapse');
            if (!adding && telegram && (service || search.value.trim().startsWith('@')) && /^[a-z0-9_]{3,32}$/.test(q)) sources.push('Telegram');
            const empty = adding && !q ? 'Введите имя или @username в Synapse' : 'Нет подходящих контактов';
            status.textContent = !people ? 'Загрузка…' : visible.length ? '' : empty;
            if (!sources.length) return;
            status.textContent = 'Поиск…';
            timer = setTimeout(async () => {
                let failed = false;
                await Promise.all(sources.map(async messenger => {
                    try {
                        const {users} = await api('/contacts/' + messenger.toLowerCase() + '/users/search.json?q=' + encodeURIComponent(q));
                        if (version !== token) return;
                        const tg = messenger === 'Telegram';
                        for (const user of users) {
                            if (visible.some(p => p.services[messenger]?.peer_id === (tg ? user.chat_id : user.id))) continue;
                            const detail = messenger + (user.username ? ' · @' + user.username : '');
                            row(remote, tg ? user.title : user.display_name, user.avatar_url, user.avatar_color, detail, false,
                                () => tg ? start(messenger, '/contacts/from-tg.json', {tg_chat_id:user.chat_id, tg_username:user.username})
                                    : start(messenger, '/contacts/synapse/start/' + user.id, {}));
                        }
                    } catch { failed = true; }
                }));
                if (version === token) status.textContent = failed ? 'Поиск по сети недоступен' :
                    local.childElementCount || remote.childElementCount ? '' : empty;
            }, 350);
        }
        function create(kind, messenger) {
            const contact = kind === 'contact';
            title.textContent = actions[kind][0];
            sort.innerHTML = icon('chevron-left');
            sort.ariaLabel = 'Назад';
            adding = messenger === 'Synapse';
            if (adding) {
                search.value = '';
                draw();
                search.focus();
                return;
            }
            list.hidden = search.parentElement.hidden = true;
            form.hidden = false;
            form.innerHTML = `<p>Telegram</p>
                <input name="title" required maxlength="64" pattern=".*\\S.*" placeholder="${contact ? 'Имя' : 'Название'}" aria-label="${contact ? 'Имя' : 'Название'}">
                ${contact ? '<input name="username" required autocapitalize="off" autocomplete="off" pattern="@[a-zA-Z0-9_]{3,32}" title="@username" placeholder="@username" aria-label="Имя пользователя Telegram">' :
                    '<textarea name="about" maxlength="255" placeholder="Описание" aria-label="Описание"></textarea>'}
                <button type="submit" class="mob-glass mob-blue">Создать</button>`;
            form.onsubmit = e => {
                e.preventDefault();
                start('Telegram', '/contacts/telegram/create', {kind, ...Object.fromEntries(new FormData(form))});
            };
            $('input',form).focus();
        }
        options.onclick = e => {
            const kind = e.target.closest('button')?.dataset.kind;
            if (!kind) return;
            if (kind === 'contact' && synapse && telegram) {
                sheet(['Synapse','Telegram'].map(m => [m, () => create(kind,m)]), actions[kind][0]);
            } else create(kind, telegram ? 'Telegram' : 'Synapse');
        };
        sort.onclick = () => {
            if (!adding && form.hidden) return sheet(['По имени','Сначала в сети'].map((label,i) =>
                [label, () => { byName = !i; draw(); }]), 'Сортировка');
            title.textContent = 'Написать сообщение';
            sort.innerHTML = icon('list');
            sort.ariaLabel = 'Сортировка';
            adding = list.hidden = search.parentElement.hidden = false;
            form.hidden = true;
            search.value = '';
            draw();
        };
        close.onclick = dismiss;
        screen.onkeydown = e => {
            if (e.key === 'Escape') { e.stopPropagation(); dismiss(); }
        };
        search.oninput = draw;
        api('/contacts/people.json').then(data => {
            if (screen.inert) return;
            people = data.people;
            draw();
        }).catch(error => { people = []; status.textContent = error.message; });
    }
    $('#mob-compose').onclick = $('#mob-add').onclick = compose;
})();
