/* A mobile profile is a layer over the live chat. No duplicate message history. */
(() => {
    'use strict';
    const m = window.mobileChats;
    const {$, all, icon, api, esc, sheet, toast, player} = m;
    const layer = document.createElement('section');
    layer.className = 'mob-layer';
    layer.hidden = true;
    layer.setAttribute('aria-label','Профиль');
    document.body.append(layer);
    let current, tab, cursor, revision = 0, page = 0, items = [], chosen = new Set();
    const labels = {members:'Участники',gallery:'Медиа',photos:'Медиа',favorite:'Избранное',
        file:'Файлы',audio:'Музыка',notes:'Голосовые',link:'Ссылки',search:'Поиск',
        stories:'Публикации',gifts:'Подарки'};
    const dateText = d => d ? new Date(d.year || 2000,d.month-1,d.day).toLocaleDateString('ru',
        {day:'numeric', month:'long',year:d.year ? 'numeric':undefined}) : '';
    const display = u => [u.first_name,u.last_name].filter(Boolean).join(' ');
    const row = (label,value,blue=false) => !value ? '' :
        '<div class="mob-row info"><small>'+esc(label)+'</small><span class="'+(blue?'mob-action':'')+'">'+esc(value)+'</span></div>';
    const key = (action, text, glyph, cls='') =>
        '<button type="button" class="'+cls+'" data-act="'+action+'" aria-label="'+esc(text)+'">' +
        (glyph ? icon(glyph) : '') + (cls.includes('only-icon') ? '' : esc(text)) + '</button>';
    const back = () => key('back','Назад','chevron-left','mob-glass only-icon');
    const avatar = c => '<button class="mob-portrait" data-act="zoom" aria-label="Фото профиля">' +
        (c.photo ? '<img src="'+esc(c.photo)+'" draggable="false" alt="">' : esc(c.name[0] || '?')) + '</button>';
    let restore;
    function close() {
        revision++;
        resetPortrait();
        observer.disconnect();
        current = null;
        layer.hidden = true;
        restore?.();
        restore = null;
        layer.replaceChildren();
        layer.classList.remove('zoomed','collapsed','choosing');
        chosen.clear();
    }
    function goBack() {
        if (layer.classList.contains('zoomed')) { settlePortrait(false); return; }
        if (chosen.size) { chosen.clear(); refreshChosen(); return; }
        if ($('form',layer)) { render(); return; }
        close();
    }
    function begin() {
        close();
        layer.hidden = false;
        restore = m.dialogBackdrop(layer, close);
        layer.innerHTML = '<header>'+back()+'</header><p>Загрузка…</p>';
        return revision;
    }
    function failed(token) {
        if (revision !== token) return;
        resetPortrait();
        current = null;
        layer.innerHTML = '<header>'+back()+'</header><p>Не удалось загрузить профиль</p>' +
            '<a href="/telegram" class="mob-action mob-row">Проверить подключение Telegram</a>';
    }
    m.contact = async (id, initialTab) => {
        const token = begin();
        const head = $('#feed-header');
        const visible = head?.dataset.contactId === String(id);
        const service = visible ? head.dataset.service : '';
        const channel = visible && head.dataset.chatType === 'channel';
        const group = channel || (visible && head.dataset.isGroup === '1');
        const presence = visible && $('.feed-header-presence__text',head)?.textContent;
        const status = (group,channel,service) => group ? (channel?'Канал':'Группа') : presence || service;
        const c = current = {
            id, service, group, channel, max:service === 'MAX' && group,
            name:visible && $('.fw-semibold',head)?.firstChild?.textContent.trim(),
            photo:visible && $('.avatar img',head)?.getAttribute('src'),
            status:status(group,channel,service)
        };
        // Paint the live chat's header immediately. The selected tab can load
        // independently, without waiting for profile metadata or Telegram.
        const preview = c.name && service;
        c.summary = api('/contacts/'+id+'/profile.json?brief=1');
        if (preview) render(initialTab);
        try {
            const data = await c.summary;
            if (token !== revision) return;
            const handle = data.messengers.find(h => h.name === service) || data.messengers[0];
            const previousPhoto = c.photo;
            Object.assign(c,data.contact);
            c.service = handle?.name || '';
            c.channel = handle?.tg_chat_type === 'channel';
            c.group = handle ? handle.group || c.channel : data.is_group;
            c.max = c.service === 'MAX' && c.group;
            c.tg = c.service === 'Telegram' && handle?.tg_chat_type === 'private' && handle.tg_chat_id;
            c.name = c.display_name;
            c.photo = c.avatar_url || previousPhoto;
            c.status = status(c.group,c.channel,c.service);
            if (!preview || service !== c.service || group !== c.group || channel !== c.channel) {
                render(initialTab);
            } else {
                $('header strong',layer).textContent = $('.mob-hero > strong',layer).textContent = c.name;
                $('.mob-fields',layer).innerHTML = fields(c);
                $('[data-act=mute]',layer).innerHTML = icon(c.muted?'bell-off':'bell') + 'звук';
                if (previousPhoto !== c.photo) {
                    $('.mob-portrait',layer).outerHTML = avatar(c);
                    c.history = c.photos = null;
                    if (layer.classList.contains('zoomed')) preparePortrait(c);
                }
            }
            if (c.tg) {
                const details = api('/contacts/'+id+'/tg_extra.json?brief=1').catch(() => null);
                c.loading = details;
                const extra = await details;
                if (token !== revision || !extra?.user_info) return;
                current.user = extra.user_info;
                const box = $('.mob-fields',layer);
                if (box) box.innerHTML = fields(current);
                const music = $('.mob-track',layer);
                if (music) music.innerHTML = track(current);
            }
        } catch { failed(token); }
    };
    async function own() {
        if ($('#contact-list').dataset.telegramConnected !== '1') { location.href='/telegram'; return; }
        const token = begin();
        try {
            const {user} = await api('/telegram/profile.json');
            if (token !== revision) return;
            current = {user,own:true, name:display(user) || user.username || 'Telegram', status:'Telegram',
                photo:user.has_photo ? '/telegram/profile/photo?v='+Date.now() : null};
            render();
        } catch { failed(token); }
    }
    const settings = $('#mob-settings');
    function site() {
        begin();
        const {first,last,username,email} = settings.dataset;
        current = {site:true, own:true, user:{first_name:first,last_name:last,username,email},
            name:[first,last].filter(Boolean).join(' '), status:'Synapse',
            photo:$('.mob-identity img')?.getAttribute('src')};
        render();
    }
    if (settings) {
        $('#mob-telegram').onclick = own;
        $('.mob-identity').onclick = e => { e.preventDefault(); site(); };
        $('.mob-edit').onclick = e => { e.preventDefault(); site(); edit(); };
    }
    function track(c) {
        const music = c.user?.music;
        if (!music) return '';
        return key('track',[music.title, music.performer].filter(Boolean).join(' · '),'music','mob-action');
    }
    function fields(c) {
        if (c.max) return '';
        const u = c.user || {};
        if (c.site) return row('электронная почта',u.email,true) +
            row('имя пользователя',u.username && '@'+u.username,true);
        return row('мобильный', u.phone && '+'+u.phone, true) +
            row('имя пользователя',u.username && '@'+u.username,true) +
            row('день рождения',dateText(u.birthday)) + row('о себе',u.about) +
            row('личная заметка',c.private_note);
    }
    function render(initialTab) {
        const c = current;
        if (!c) return;
        resetPortrait();
        chosen.clear();
        layer.classList.remove('zoomed','collapsed');
        layer.style.setProperty('--shrink',1);
        const tabs = c.own ? ['stories','gifts'] : c.max ? ['members','photos'] : [
            ...(c.group && !c.channel && c.service === 'Telegram' ? ['members'] : []),
            'gallery','favorite','file','audio','notes','link'];
        layer.innerHTML = '<header>' + back() + '<div><strong>'+esc(c.name)+'</strong><small></small></div>' +
            (!c.group ? key('edit','Изм.',null,'mob-glass') : '') + '</header>' +
            '<div class="mob-hero">'+avatar(c)+'<strong>'+esc(c.name)+'</strong><span>'+esc(c.status)+'</span></div>' +
            (!c.own ? '<div class="mob-actions">' + key('mute','звук',c.muted?'bell-off':'bell') +
                key('search','поиск','search') + key('more','ещё','more-horizontal')+'</div>' : '') +
            '<div class="mob-track">'+track(c)+'</div><div class="mob-box mob-fields">'+fields(c)+'</div>' +
            (c.site ? '<div class="mob-box">'+key('edit','Изменить профиль','pencil','mob-row mob-action')+
                '<a class="mob-row mob-action" href="/devices">'+icon('smartphone')+'Устройства</a></div>' :
                '<div class="mob-rail"><nav>' + tabs.map(t=>'<button data-tab="'+t+'">'+labels[t]+'</button>').join('') +
                '</nav>'+key('next','Другие разделы','chevron-right','only-icon')+'</div><div class="mob-library"></div>');
        layer.scrollTop = 0;
        if (!c.site) {
            const nav = $('.mob-rail nav',layer);
            const next = $('[data-act=next]',layer);
            next.hidden = nav.scrollWidth <= nav.clientWidth;
            nav.onscroll = () => next.classList.toggle('reverse', nav.scrollLeft + nav.clientWidth >= nav.scrollWidth-2);
            switchTab(initialTab === 'search' ? 'search' : tabs[0]);
        }
    }
    layer.onscroll = () => {
        if ($('form',layer)) return;
        layer.style.setProperty('--shrink',Math.min(1,Math.max(.42,1-layer.scrollTop/160)));
        layer.classList.toggle('collapsed',layer.scrollTop > 104);
    };
    // Keep the portrait mounted throughout the pull. Only the two neighbouring
    // photos need to be fetched for an interactive horizontal transition.
    let pull, photoIndex = 0;
    function resetPortrait() {
        pull = null;
        photoIndex = 0;
        layer.classList.remove('zoomed','dragging-portrait');
    }
    function avatarHistory(c) {
        if (c.site || (!c.own && c.service !== 'Telegram')) return null;
        if (!c.history) {
            const path = c.own ? '/telegram/profile' : '/contacts/'+c.id;
            c.history = api(path+'/avatars.json').catch(() => { c.history = null; return null; });
        }
        return c.history;
    }
    function showPortrait(c, index) {
        const button = $('.mob-portrait',layer);
        const photos = c.photos || [c.photo];
        photoIndex = Math.max(0, Math.min(photos.length-1, index));
        button.style.removeProperty('--slide');
        const first = $('img',button);
        if (!first) return;
        first.dataset.index = 0;
        for (let i=photoIndex-1; i<=photoIndex+1; i++) {
            if (!photos[i] || $('img[data-index="'+i+'"]',button)) continue;
            const img = new Image();
            img.alt = '';
            img.draggable = false;
            img.dataset.index = i;
            img.style.setProperty('--position',i-photoIndex);
            img.onerror = () => {
                if (!img.isConnected) return;
                img.remove();
                if (photoIndex !== i) return;
                showPortrait(c,0);
                toast('Не удалось загрузить фото');
            };
            img.src = photos[i];
            button.append(img);
        }
        for (const img of all('img',button)) img.style.setProperty('--position',img.dataset.index-photoIndex);
        let bars = $('.mob-portrait-bars',button);
        if (!bars && photos.length > 1) {
            bars = document.createElement('span');
            bars.className = 'mob-portrait-bars';
            bars.innerHTML = '<i></i>'.repeat(photos.length);
            button.append(bars);
        }
        if (bars) {
            all('i',bars).forEach((bar,i) => bar.classList.toggle('active',i===photoIndex));
            button.setAttribute('aria-label','Фото профиля '+(photoIndex+1)+' из '+photos.length);
        }
    }
    async function preparePortrait(c) {
        if (c.photos) return showPortrait(c,photoIndex);
        const data = await avatarHistory(c);
        if (c !== current || !data?.items?.length || !layer.classList.contains('zoomed')) return;
        c.photos = [c.photo,...data.items.slice(1).map(item=>item.url).filter(Boolean)];
        showPortrait(c,photoIndex);
    }
    function settlePortrait(open) {
        const hero = $('.mob-hero',layer);
        layer.classList.remove('dragging-portrait');
        layer.classList.toggle('zoomed',open);
        hero.style.removeProperty('--expand');
        hero.style.removeProperty('--stretch');
        if (open) preparePortrait(current);
        else if (photoIndex) showPortrait(current,0);
    }
    layer.addEventListener('touchstart', e => {
        if (pull || e.touches.length !== 1 || layer.scrollTop > 0 || !current?.photo ||
            e.target.closest('form,header,.mob-rail,.mob-record,.record-focus,input,textarea,audio')) return;
        const point = e.touches[0];
        pull = {x:point.clientX,y:point.clientY,start:e.timeStamp,
            open:layer.classList.contains('zoomed'),button:e.target.closest('.mob-portrait')};
    }, {passive:true});
    layer.addEventListener('touchmove', e => {
        if (!pull) return;
        if (e.touches.length !== 1 || !e.cancelable) return finishPull(null);
        const dx = e.touches[0].clientX-pull.x, dy = e.touches[0].clientY-pull.y;
        if (!pull.axis) {
            if (Math.hypot(dx,dy) < 5) return;
            const horizontal = Math.abs(dx) > Math.abs(dy);
            if (horizontal ? !(pull.open && pull.button) : !pull.open && dy < 0) {
                pull = null;
                return;
            }
            pull.axis = horizontal ? 'x' : 'y';
            layer.classList.add('dragging-portrait');
            if (!pull.open) avatarHistory(current);
        }
        e.preventDefault();
        if (pull.axis === 'x') {
            const next = current.photos?.[photoIndex-Math.sign(dx)];
            pull.button.style.setProperty('--slide',(next ? dx : dx*.18)+'px');
        } else {
            const hero = $('.mob-hero',layer);
            const distance = (pull.open ? 100 : 0) + dy;
            hero.style.setProperty('--expand',Math.max(0,Math.min(1,distance/100)));
            hero.style.setProperty('--stretch',Math.min(54,Math.max(0,distance-100)*.3)+'px');
        }
    }, {passive:false});
    function finishPull(e) {
        const drag = pull;
        pull = null;
        if (!drag?.axis) return;
        if (e?.cancelable) e.preventDefault();
        layer.classList.remove('dragging-portrait');
        const point = e?.changedTouches[0];
        const threshold = point && e.timeStamp-drag.start < 200 ? 22 : 42;
        if (drag.axis === 'x') {
            const dx = point ? point.clientX-drag.x : 0;
            showPortrait(current,photoIndex-(Math.abs(dx) >= threshold ? Math.sign(dx) : 0));
        } else {
            const dy = point ? point.clientY-drag.y : 0;
            settlePortrait(drag.open ? dy > -threshold : dy >= threshold);
        }
    }
    layer.addEventListener('touchend',finishPull,{passive:false});
    layer.addEventListener('touchcancel',()=>finishPull(null));
    function jump(item) {
        const c = current;
        close();
        if (c.channel && item.message_id && !$('.bubble-row[data-message-id="'+item.message_id+'"]')) {
            window.openContactSPA(c.id,c.service,{scrollToMessageId:item.message_id,replace:true,skipChannelSync:true});
        } else if (item.topic_id && String(item.topic_id) !== $('#feed-header')?.dataset.topicId) {
            window.openContactSPA(c.id,item.messenger || c.service,{topicId:item.topic_id,scrollToMessageId:item.message_id});
        } else window.revealChatMessage(item.message_id);
    }
    async function setting(action) {
        const c = current;
        const data = await api('/contacts/'+c.id+'/'+action, new URLSearchParams());
        if (current !== c) return;
        Object.assign(c,data);
        if (action === 'mute') {
            $('[data-act=mute]',layer).innerHTML = icon(c.muted?'bell-off':'bell') + 'звук';
            toast(c.muted?'Звук выключен':'Звук включён');
        } else if (action === 'archive') {
            close();
            $('#feed-header .feed-back-btn')?.click();
            $('.contact-row-wrap[data-contact-id="'+c.id+'"]')?.remove();
            window._refreshFolders?.();
        } else toast(c.pinned ? 'Чат закреплён' : 'Чат откреплён');
        if (data.tg_synced === false) toast('Изменение сохранено только в Synapse');
    }
    function more() {
        const c = current;
        sheet([[c.pinned?'Открепить чат':'Закрепить чат',()=>setting('pin')],
            [c.archived?'Вернуть из архива':'Архивировать',()=>setting('archive')],
            ['Удалить чат',()=>window.deleteMobileChat(c.id),true]],c.name);
    }
    async function edit() {
        const c = current;
        if (c.loading) await c.loading;
        if (current !== c || $('form',layer)) return;
        observer.disconnect();
        const u = c.user || {};
        const tg = c.tg && u.id === c.tg && !u.is_self && !u.is_bot;
        const original = c.name.trim().split(/\s+/);
        const first = c.own ? u.first_name : original.shift();
        const last = c.own ? u.last_name : original.join(' ');
        const birthday = u.birthday?.year ? [u.birthday.year,String(u.birthday.month).padStart(2,'0'),String(u.birthday.day).padStart(2,'0')].join('-') : '';
        const field = (name,title,value,type='text') =>
            '<label class="mob-row"><input type="'+type+'" placeholder="'+title+'" aria-label="'+title+'" name="'+name+'" value="'+esc(value)+'" maxlength="128" '+(name==='first_name'?'required':'')+'></label>';
        resetPortrait();
        layer.classList.remove('zoomed','collapsed');
        layer.style.setProperty('--shrink',1);
        layer.innerHTML = '<form><header>'+key('back','Отмена','close','mob-glass only-icon')+
            '<button type="submit" class="mob-glass mob-blue" aria-label="Сохранить">'+icon('check')+'</button></header>'+
            '<div class="mob-hero">'+avatar(c)+(c.own ? key('photo','Изменить фотографию',null,'mob-action'):'')+'</div>'+
            '<input hidden type="file" accept="image/jpeg,image/png,image/webp">'+
            '<div class="mob-box">'+field('first_name','Имя',first)+field('last_name','Фамилия',last)+'</div>'+
            (c.site ? '<div class="mob-box">'+field('username','Имя пользователя',u.username)+
                field('email','Электронная почта',u.email,'email')+'</div><p>Электронная почта для входа в Synapse</p>'+
                '<div class="mob-box"><a class="mob-row mob-action" href="/profile#password">Сменить пароль</a>'+
                '<a class="mob-row mob-danger" href="/logout">Выйти из Synapse</a></div><div class="mob-box">'+
                key('delete-site','Удалить аккаунт Synapse','trash','mob-row mob-danger')+'</div>' :
            '<div class="mob-box"><label class="mob-row"><textarea name="note" rows="2" maxlength="'+(c.own?140:1000)+'" placeholder="'+(c.own?'О себе':'Заметка')+'">'+
            esc(c.own ? u.about : c.private_note)+'</textarea></label></div>'+
            (c.own ?
                '<div class="mob-box"><label class="mob-row">День рождения<input aria-label="День рождения" type="date" name="birthday" value="'+birthday+'"></label></div>' +
                '<div class="mob-box">'+row('номер',u.phone && '+'+u.phone,true)+field('username','Имя пользователя',u.username && '@'+u.username)+'</div>' +
                '<p>Смена номера доступна в Telegram. В Synapse можно подключить один аккаунт Telegram.</p>' +
                '<div class="mob-box"><a class="mob-row mob-action" href="/telegram">Управление подключением</a>' +
                key('logout','Выйти из Telegram','log-out','mob-row mob-danger')+'</div>' :
                '<p>Заметка видна только вам в Synapse.</p>' +
                (tg ? '<div class="mob-box">'+
                    key('birthday','Предложить день рождения','plus','mob-row mob-action')+
                    key('suggest','Предложить фото','image','mob-row mob-action')+
                    key('photo','Установить фото для себя','image','mob-row mob-action')+'</div>'+
                    '<p>Имя и фото сохраняются в Telegram. Предложенное фото увидит собеседник.</p>'+
                    (u.contact ? '<div class="mob-box">'+key('remove','Удалить контакт','trash','mob-row mob-danger')+'</div>':'')
                    : '<p>Изменения сохранятся в Synapse.</p>')))+'</form>';
        layer.scrollTop = 0;
        const form = $('form',layer);
        const upload = $('input[type=file]',form);
        upload.onchange = async () => {
            const file = upload.files[0];
            if (!file) return;
            try {
                const image = await createImageBitmap(file);
                const size = Math.min(image.width,image.height);
                const canvas = document.createElement('canvas');
                canvas.width = canvas.height = Math.min(size,1024);
                canvas.getContext('2d').drawImage(image,(image.width-size)/2,(image.height-size)/2,size,size,0,0,canvas.width,canvas.height);
                image.close();
                form.photo = await new Promise(resolve => canvas.toBlob(resolve,'image/jpeg',.9));
                form.mode = upload.dataset.mode;
                $('.mob-portrait',form).innerHTML = '<img alt="" src="'+canvas.toDataURL('image/jpeg',.75)+'">';
                toast(form.mode==='suggest'?'Галочка отправит предложение фото':'Нажмите галочку, чтобы сохранить');
            } catch { toast('Не удалось открыть фото'); }
        };
        form.onsubmit = async e => {
            e.preventDefault();
            const btn = $('[type=submit]',form);
            if (btn.disabled) return;
            const data = new FormData();
            const firstName = form.elements.first_name.value.trim(), lastName = form.elements.last_name.value.trim();
            if (!firstName) return toast('Введите имя');
            const name = [firstName,lastName].filter(Boolean).join(' ');
            if (c.site) {
                const email = form.elements.email.value.trim();
                const username = form.elements.username.value.trim();
                btn.disabled = true;
                try {
                    const response = await fetch('/profile/update',{method:'POST',
                        headers:{'X-Requested-With':'XMLHttpRequest'},
                        body:new URLSearchParams({name:firstName,surname:lastName,email,username})});
                    const result = await response.json();
                    if (!result.ok) return toast(result.detail);
                    Object.assign(settings.dataset,{first:firstName,last:lastName,email,username:result.username});
                    $('.mob-identity strong').textContent = name;
                    $('.mob-identity span:not(.avatar)').textContent = 'Synapse · @'+result.username;
                    $('.mob-identity small').textContent = email;
                    if (form.photo) {
                        const photo = new FormData();
                        photo.set('avatar',form.photo,'avatar.jpg');
                        await api('/home/avatar',photo);
                        all('.mob-identity .avatar').forEach(el =>
                            el.innerHTML = '<img alt="" src="/home/avatar?v='+Date.now()+'">');
                    }
                    if (current === c) site();
                } catch { toast('Не удалось сохранить все изменения'); }
                finally { btn.disabled = false; }
                return;
            }
            const nameChanged = c.own ? firstName !== (u.first_name || '') ||
                lastName !== (u.last_name || '') : name !== c.name;
            if (nameChanged) {
                data.set('first_name',firstName);
                data.set('last_name',lastName);
            }
            if (c.own) {
                const username = form.elements.username.value.trim().replace(/^@/,'');
                if (username !== (u.username || '')) data.set('username',username);
                if (form.elements.note.value !== (u.about || '')) data.set('about',form.elements.note.value);
                if (form.elements.birthday.value !== birthday) data.set('birthday',form.elements.birthday.value);
            } else {
                data.set('private_note',form.elements.note.value);
                data.set('display_name',name);
            }
            if (form.photo) {
                data.set('photo',form.photo,'avatar.jpg');
                data.set('photo_mode',form.mode);
            }
            const remote = tg && (nameChanged || form.photo);
            if (remote) data.set('peer',c.tg);
            if (form.mode==='suggest' && !await window.confirmDialog({title:'Предложить фото?',text:c.name+' получит фотографию в Telegram.',okLabel:'Предложить'})) return;
            btn.disabled = true;
            try {
                await api(c.own ? '/telegram/profile' : '/contacts/'+c.id+(remote?'/telegram-profile':'/rename'),data);
                if (current !== c) return;
                if (c.own) { await own(); return; }
                c.name = name;
                c.private_note = form.elements.note.value;
                if (form.photo && form.mode !== 'suggest') {
                    c.photo = $('.mob-portrait img',form).src;
                    c.photos = c.history = null;
                }
                const title = $('#feed-header .fw-semibold');
                if (title?.firstChild) title.firstChild.textContent = name;
                render();
            } catch { toast('Не удалось сохранить все изменения. Проверьте данные и подключение.'); }
            finally { btn.disabled = false; }
        };
    }
    function suggestBirthday() {
        const field = $('#composer-text');
        if (!field || field.value.trim()) return toast('Сначала завершите черновик в чате');
        const input = document.createElement('input');
        input.type = 'date';
        input.ariaLabel = 'Дата рождения';
        input.onchange = () => {
            if (!input.value) return;
            close();
            field.value = 'Предлагаю указать день рождения — ' + new Date(input.value+'T12:00:00').toLocaleDateString('ru');
            field.dispatchEvent(new Event('input',{bubbles:true}));
            field.focus();
        };
        $('[data-act=birthday]',layer).replaceWith(input);
        input.focus();
        input.showPicker?.();
    }
    async function remove() {
        const c = current;
        const ok = await window.confirmDialog({title:'Удалить контакт из Telegram?',
            text:c.name+' останется в списке чатов. Переписка сохранится.',okLabel:'Удалить',danger:true});
        if (!ok) return;
        await api('/contacts/'+c.id+'/telegram-profile',new URLSearchParams({action:'remove',peer:c.tg,confirm:c.tg}));
        c.user.contact = false;
        render();
        toast('Контакт удалён из Telegram');
    }
    async function logout() {
        if (!await window.confirmDialog({title:'Выйти из Telegram?',text:'Synapse отключится от Telegram. Аккаунт Telegram сохранится.',okLabel:'Выйти',danger:true})) return;
        const form = document.createElement('form');
        form.method = 'post';
        form.action = '/telegram/logout';
        document.body.append(form);
        form.submit();
    }
    function deleteSite() {
        // Keep both server-side checks from the account page.
        layer.innerHTML = '<form method="post" action="/profile/delete" autocomplete="off">'+
            '<header>'+back()+'</header><h2>Удалить аккаунт Synapse?</h2>'+
            '<p>Ваши данные и копии сообщений в Synapse будут удалены. Аккаунт Telegram сохранится. Отменить удаление нельзя.</p>'+
            '<div class="mob-box"><label class="mob-row"><input type="password" name="delete_password" placeholder="Текущий пароль" required autocomplete="current-password"></label>'+
            '<label class="mob-row"><input type="text" name="delete_confirmation" placeholder="Напишите УДАЛИТЬ" required pattern="УДАЛИТЬ"></label></div>'+
            '<div class="mob-box"><button type="submit" class="mob-row mob-danger">Удалить аккаунт Synapse</button>'+
            key('back','Отмена',null,'mob-row mob-action')+'</div></form>';
        layer.scrollTop = 0;
    }
    function switchTab(next) {
        observer.disconnect();
        cursor = '';
        tab = next;
        chosen.clear();
        refreshChosen();
        items = [];
        page++;
        const area = $('.mob-library',layer);
        all('[data-tab]',layer).forEach(b => {
            b.classList.toggle('on',b.dataset.tab === next);
            if (b.dataset.tab === next) {
                const rail = b.parentElement;
                rail.scrollTo({left:b.offsetLeft - (rail.clientWidth-b.offsetWidth)/2,behavior:'smooth'});
            }
        });
        $('header small',layer).textContent = labels[next];
        area.innerHTML = (next==='search' ? '<input type="search" placeholder="'+
            (current.channel ? 'Поиск по каналу' : 'Поиск в чате')+'">' : '') +
            '<div class="mob-content"></div>';
        if (next === 'search') {
            const field = $('input',area);
            let timer;
            field.oninput = () => {
                page++;
                clearTimeout(timer);
                items = [];
                $('.mob-content',area).replaceChildren();
                if (field.value.trim()) timer = setTimeout(()=> {
                    if (field.isConnected) load(field.value);
                },300);
            };
            field.focus();
            area.scrollIntoView({block:'start'});
        } else load();
    }
    const observer = new IntersectionObserver(entries => {
        for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            const row = entry.target;
            observer.unobserve(row);
            const media = $('audio,video',row);
            if (!media || !row.isConnected) continue;
            if (media.tagName === 'VIDEO' && current?.service === 'Telegram'
                    && (current.group || current.channel)) continue;
            media.onloadedmetadata = () => {
                const duration = $('.duration',row);
                if (duration && Number.isFinite(media.duration)) duration.textContent = player.time(media.duration)+' · ';
            };
            media.src = media.dataset.url;
        }
    });
    function template(item,i) {
        const attr = 'data-item="'+i+'"';
        if (tab === 'stories') {
            const image = item.preview ? '<img alt="" src="data:image/jpeg;base64,'+esc(item.preview)+'">' : '';
            return '<button class="mob-tile" '+attr+' aria-label="'+esc(item.caption || 'Публикация')+'">'+
                image+icon(item.kind==='video'?'play':'image')+'</button>';
        }
        if (tab === 'gifts') {
            const date = item.date ? new Date(item.date).toLocaleDateString('ru') : '';
            return '<div class="mob-row"><i>'+esc(item.emoji)+'</i><span>'+esc(item.title)+'</span><small>'+esc(date)+'</small></div>';
        }
        if (tab === 'members') {
            const photo = item.tg_user_id ? '/contacts/telegram-author/'+Number(item.tg_user_id)+'/photo' : '';
            return '<button class="mob-row mob-member" '+attr+'><span class="avatar">'+esc(item.name?.[0])+
                (photo?'<img loading="lazy" src="'+photo+'" alt="">':'')+'</span><span>'+esc(item.name)+'</span><small>'+esc(item.username)+'</small></button>';
        }
        if (tab === 'search' || tab === 'favorite')
            return '<button class="mob-row" '+attr+'><span>'+esc(item.text || item.snippet)+'</span><small>'+esc(item.time)+'</small></button>';
        if (tab === 'link') return '<a class="mob-row mob-action" href="'+esc(item.url)+'" target="_blank" rel="noopener noreferrer">'+icon('link')+esc(item.url)+'</a>';
        if (item.preview_url) return '<button class="mob-tile" '+attr+'><img alt="Фото" loading="lazy" src="'+
            esc(item.preview_url)+'" data-restore-url="/attachments/'+Number(item.id)+'/restore"></button>';
        if (!item.url) return '<button class="mob-row" '+attr+'>'+icon(item.restore_url?'download':'alert-circle')+
            (item.restore_url?'Загрузить':'Файл недоступен')+'</button>';
        const url = esc(item.url);
        const video = '<video muted playsinline preload="metadata" data-url="'+url+'#t=0.01"></video>';
        if (tab === 'gallery' || tab === 'photos') {
            return '<button class="mob-tile" '+attr+'>'+(item.kind==='image'?'<img alt="Фото" loading="lazy" src="'+url+'">':video+icon('play'))+'</button>';
        }
        if (tab === 'file') return '<a class="mob-row" href="'+url+'" download>'+icon('file')+esc(item.name || 'Файл')+'</a>';
        const title = tab === 'audio' ? item.name || 'Музыка' :
            item.outgoing ? 'Вы' : current.group ? item.author : current.name;
        const date = new Date(item.created_at).toLocaleString('ru',{day:'numeric',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit'});
        return '<button class="mob-record" '+attr+' data-src="'+url+'"><span class="mob-round">'+
            (item.kind==='video_note'?video:'<audio preload="metadata" data-url="'+url+'"></audio>')+
            '<span class="mp-icon">'+player.playIcon(player.playing(item.url))+'</span></span>'+
            '<span><strong>'+esc(title)+'</strong><small><span class="duration"></span>'+esc(date)+'</small></span></button>';
    }
    async function load(query='') {
        const c = current, version = page;
        const root = $('.mob-content',layer);
        const url = '/contacts/'+c.id;
        const service = encodeURIComponent(c.service);
        const limit = 30;
        const offset = items.length;
        const path = c.own ? '/telegram/profile/library.json?kind='+tab+'&offset='+encodeURIComponent(cursor) :
            tab==='members' ? url+'/members.json?messenger='+service :
            tab==='search' ? '/contacts/search.json?contact_id='+c.id+'&messenger='+service+'&q='+encodeURIComponent(query) :
            url+'/media.json?kind='+tab+'&messenger='+service+'&limit='+limit+'&offset='+offset;
        const loading = document.createElement('p');
        loading.textContent = 'Загрузка…';
        root.append(loading);
        try {
            const data = await api(path);
            if (version !== page || c !== current || !root.isConnected) return;
            loading.remove();
            const batch = data.items || data.members || data.matches || [];
            cursor = data.next;
            items.push(...batch);
            if (data.partial) root.insertAdjacentHTML('beforeend','<small class="mob-caption">Участники по полученным уведомлениям</small>');
            if (!items.length && !cursor) {
                root.insertAdjacentHTML('beforeend','<p>'+({members:'Нет доступных участников',search:'Ничего не найдено',
                    stories:'Публикаций пока нет',gifts:'Подарков пока нет',
                    favorite:'Здесь появятся сообщения, добавленные в избранное в Synapse',notes:'Голосовых сообщений пока нет',
                    photos:'Фотографий пока нет'}[tab] || 'Здесь пока пусто')+'</p>');
                return;
            }
            const group = document.createElement('div');
            group.className = ['photos','gallery','stories'].includes(tab) ? 'mob-grid' : 'mob-box';
            group.innerHTML = batch.map((it,i)=>template(it,i+offset)).join('');
            root.append(group);
            // Audio without native controls occupies no pixels, so observe its visible row.
            all('video,audio',group).forEach(node=>observer.observe(node.closest('[data-item]')));
            all('.mob-member img',group).forEach(img=>img.onerror=()=>img.remove());
            if (cursor || (!c.own && data.items && batch.length === limit)) root.insertAdjacentHTML('beforeend',key('load','Загрузить ещё',null,'mob-row mob-action'));
            if (chosen.size) refreshChosen();
        } catch { loading.textContent = 'Не удалось загрузить данные'; }
    }
    function refreshChosen() {
        $('.mob-batch',layer)?.remove();
        all('.mob-record',layer).forEach(n=>n.classList.toggle('checked',chosen.has(items[n.dataset.item])));
        layer.classList.toggle('choosing',!!chosen.size);
        if (!chosen.size) return;
        layer.insertAdjacentHTML('beforeend','<div class="mob-batch mob-glass">'+key('clear','Отмена')+
            '<span>Выбрано '+chosen.size+'</span>'+key('delete','Удалить','trash','only-icon mob-danger')+
            (current.service==='Telegram'?key('forward','Переслать','forward','only-icon'):'')+'</div>');
    }
    function forward(records) {
        const ids = records.map(item=>item.message_id);
        close();
        window.openForwardModal(ids.length===1 ? ids[0] : ids);
    }
    function discard(records) {
        const c = current;
        async function remove(scope) {
            const ids = records.map(item=>item.message_id);
            const result = await api('/messages/delete-bulk',new URLSearchParams({ids:ids.join(','),scope}));
            if (ids.includes(Number(player.current()?.id))) player.stop();
            if (result.tg_deleted === false) toast('Удалено только в Synapse');
            if (current !== c) return;
            for (const id of ids) $('.bubble-row[data-message-id="'+id+'"]')?.remove();
            switchTab(tab);
            refreshChosen();
            window.__skillwoodPollMessages?.();
        }
        const actions = [['Удалить у меня',()=>remove('self'),true]];
        if (records.every(it=>it.can_delete_all)) actions.unshift([m.deleteLabel(),()=>remove('all'),true]);
        sheet(actions,'Удалить выбранные сообщения?');
    }
    function recordMenu(node) {
        m.consumeHold();
        const item = items[node.dataset.item];
        const focus = document.createElement('div');
        focus.className = 'popover-menu mobile-focus record-focus';
        const content = document.createElement('div');
        content.className = 'mob-focus-content';
        const preview = node.cloneNode(true);
        preview.inert = true;
        preview.removeAttribute('data-item');
        $('audio',preview)?.remove();
        const actions = document.createElement('section');
        actions.className = 'mob-menu-actions';
        const entries = [
            ['Показать в чате','messages',()=>jump(item)],
            ...(item.messenger==='Telegram' ? [['Переслать','forward',()=>forward([item])]] : []),
            ['Удалить','trash',()=>discard([item]),'danger'],
            ['Выбрать','check',()=>{chosen.add(item); refreshChosen();},'select-msg-btn']
        ];
        for (const [title,glyph,action,cls] of entries) {
            const button = document.createElement('button');
            button.className = cls || '';
            button.innerHTML = icon(glyph)+title;
            button.onclick = () => { focus.remove(); action(); };
            actions.append(button);
        }
        content.append(preview,actions);
        focus.append(content);
        focus.onclick = e => { if (!e.target.closest('button')) focus.remove(); };
        layer.append(focus);
        content.style.marginTop = Math.max(12,Math.min(node.getBoundingClientRect().top,innerHeight-content.offsetHeight-20))+'px';
    }
    let hold, blocked;
    function cancel() { clearTimeout(hold?.timer); hold = null; }
    layer.addEventListener('pointerdown', e => {
        cancel();
        blocked = null;
        const record = e.target.closest('.mob-record');
        if (!record || chosen.size || e.button !== 0) return;
        hold = {x:e.clientX,y:e.clientY,timer:setTimeout(()=>{
            if (record.isConnected) { blocked = record; recordMenu(record); }
        },490)};
    });
    layer.onpointermove = e => { if (hold && Math.hypot(e.clientX-hold.x,e.clientY-hold.y)>8) cancel(); };
    layer.onpointerup = layer.onpointercancel = layer.onpointerleave = cancel;
    layer.oncontextmenu = e => {
        const record = e.target.closest('.mob-record');
        if (!record) return;
        cancel();
        e.preventDefault();
        if (!chosen.size && blocked !== record) recordMenu(record);
    };
    async function openItem(node) {
        if (blocked === node) return;
        const item = items[node.dataset.item];
        if (tab === 'stories') {
            const url = '/telegram/profile/story/'+item.id;
            if (item.kind === 'video') window.openProfileVideo(url);
            else window.__skillwoodOpenAvatars([url]);
            return;
        }
        if (chosen.size) {
            if (chosen.has(item)) chosen.delete(item); else chosen.add(item);
            refreshChosen();
            return;
        }
        if (tab==='members') {
            const actions = [];
            if (item.tg_user_id) {
                const data = await api('/contacts/by-tg.json?tg_user_id='+item.tg_user_id);
                actions.push(['Открыть чат',async()=>{
                    const chat = data.contact_id ? data : await api('/contacts/from-tg.json',
                        new URLSearchParams({tg_chat_id:item.tg_user_id}));
                    if (!chat.contact_id) return toast('Не удалось открыть чат');
                    close();
                    window.openContactSPA(chat.contact_id,'Telegram');
                }]);
                actions.push(['Фото профиля',()=>window.__skillwoodOpenAvatars(['/contacts/telegram-author/'+item.tg_user_id+'/photo'])]);
            }
            if (!actions.length) actions.push(['Скопировать имя',()=>navigator.clipboard.writeText(item.name)]);
            sheet(actions,[item.name,item.username].filter(Boolean).join(' · '));
        } else if (['favorite','search'].includes(tab)) jump(item);
        else if (item.kind==='image' && (item.preview_url || item.url)) {
            window.openSynapsePhotos($('img',node),layer.querySelectorAll('.mob-tile[data-item] img'));
        } else if (!item.url) {
            if (!item.restore_url) return jump(item);
            node.disabled = true;
            node.textContent = 'Загрузка…';
            try {
                let data;
                do {
                    data = await api(item.restore_url,new URLSearchParams());
                    if (data.status==='loading') await new Promise(resolve=>setTimeout(resolve,1200));
                } while (data.status==='loading' && node.isConnected);
                if (data.stream && data.attachment?.url) {
                    if (item.kind === 'video' && window.openProfileVideo)
                        window.openProfileVideo(data.attachment.url);
                    else if (item.kind === 'image' && window.__skillwoodOpenAvatars)
                        window.__skillwoodOpenAvatars([data.attachment.url]);
                    else jump(item);
                    return;
                }
                if (node.isConnected) switchTab(tab);
            } finally { node.disabled = false; node.textContent = 'Загрузить'; }
        } else if (item.kind==='video') jump(item);
        else {
            const isPlaying = player.playing(item.url);
            player.play({id:item.message_id,src:item.url,kind:item.kind,author:$('strong',node).textContent,
                messenger:item.messenger,contact:current.id,topicId:item.topic_id});
            if (item.kind==='video_note' && !isPlaying) jump(item);
        }
    }
    layer.onclick = async e => {
        try {
            const btn = e.target.closest('button');
            if (!btn) return;
            if (current?.summary && ['edit','mute','more'].includes(btn.dataset.act)) {
                await current.summary;
                if (!btn.isConnected) return;
            }
            if (btn.dataset.tab) { switchTab(btn.dataset.tab); return; }
            if (btn.hasAttribute('data-item')) { await openItem(btn); return; }
            const nav = $('.mob-rail nav',layer);
            switch (btn.dataset.act) {
            case 'back': goBack(); break;
            case 'edit': await edit(); break;
            case 'track': {
                const audio = document.createElement('audio');
                audio.src = current.own ? '/telegram/profile/music' : '/contacts/'+current.id+'/telegram-music';
                audio.controls = true;
                audio.onplay = () => player.current()?.media.pause();
                audio.onerror = () => toast('Трек недоступен');
                btn.replaceWith(audio);
                audio.play().catch(()=>{});
                break;
            }
            case 'mute': await setting('mute'); break;
            case 'more': more(); break;
            case 'search': switchTab('search'); break;
            case 'zoom':
                if ($('form',layer)) { if (current.own) $('[data-act=photo]',layer).click(); break; }
                if (current.photo) {
                    if (layer.classList.contains('zoomed') && current.photos?.length > 1) {
                        const side = e.detail ? e.clientX / layer.clientWidth : .5;
                        if (side < .4 || side > .6) showPortrait(current,photoIndex+(side < .4 ? -1 : 1));
                        else window.__skillwoodOpenAvatars(current.photos,btn,null,photoIndex);
                    } else window.__skillwoodOpenAvatars([current.photo],btn,avatarHistory(current));
                    break;
                }
                layer.scrollTop = 0;
                settlePortrait(!layer.classList.contains('zoomed'));
                break;
            case 'suggest': case 'photo': {
                const upload = $('input[type=file]',layer);
                upload.dataset.mode = btn.dataset.act;
                upload.value = '';
                upload.click();
                break;
            }
            case 'birthday': suggestBirthday(); break;
            case 'logout': await logout(); break;
            case 'delete-site': deleteSite(); break;
            case 'remove': await remove(); break;
            case 'next': nav.scrollBy({left:(btn.classList.contains('reverse')?-1:1)*nav.clientWidth*.8,behavior:'smooth'}); break;
            case 'load': btn.remove(); await load(); break;
            case 'clear': chosen.clear(); refreshChosen(); break;
            case 'forward': forward([...chosen]); break;
            case 'delete': discard([...chosen]); break;
            }
        } catch (error) { toast(error.message); }
    };
    document.addEventListener('keydown',e=>{
        if (e.defaultPrevented) return;
        if (e.key==='Escape' && $('.record-focus',layer)) { $('.record-focus',layer).remove(); return; }
        if (!layer.hidden && e.key==='Escape' && !$('.mob-sheet,#confirm-modal.open,.avatar-lightbox:not([hidden]),.lightbox.open')) goBack();
    });
    window.addEventListener('popstate',close);
    matchMedia('(max-width:767.98px)').addEventListener('change',close);
})();
