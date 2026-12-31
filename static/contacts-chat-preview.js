(function () {
    'use strict';

    let active = null;

    function close() {
        if (!active) return;
        const old = active;
        active = null;
        old.controller.abort();
        old.root.remove();
    }

    function element(tag, cls, text) {
        const node = document.createElement(tag);
        if (cls) node.className = cls;
        if (text != null) node.textContent = text;
        return node;
    }

    function messageRow(message) {
        const row = element('div', 'chat-preview-row' + (message.outgoing ? ' outgoing' : ''));
        const bubble = element('div', 'chat-preview-bubble');
        if (!message.outgoing && message.display_author) {
            bubble.appendChild(element('div', 'chat-preview-author', message.display_author));
        }
        // A saved Telegram photo has no remote preview after deletion.
        // Only use the attachment URL provided for an ordinary local copy.
        const savedPhoto = message.deleted && message.messenger_name === 'Telegram'
            && message.ttl_seconds == null;
        const photo = (message.attachments || []).find(item => item.kind === 'image' &&
            (message.deleted ? savedPhoto && item.availability === 'local' && item.url : item.preview_url));
        if (photo) {
            const image = element('img', 'chat-preview-image');
            image.loading = 'lazy';
            image.alt = '';
            if (photo.width > 0 && photo.height > 0) {
                image.style.aspectRatio = String(photo.width) + ' / ' + String(photo.height);
            }
            image.src = message.deleted ? photo.url : photo.preview_url;
            bubble.appendChild(image);
        }
        let text = message.text || '';
        if (!text && !photo && (message.attachments || []).length) {
            const kind = message.attachments[0].kind;
            text = ({image: 'Фото', video: 'Видео', video_note: 'Видеосообщение',
                audio: 'Аудио', voice: 'Голосовое сообщение'})[kind] || 'Вложение';
        }
        if (message.deleted) text = 'Сообщение удалено';
        if (text) bubble.appendChild(element('div', 'chat-preview-text', text));
        if (message.time) bubble.appendChild(element('span', 'chat-preview-time', message.time));
        row.appendChild(bubble);
        return row;
    }

    async function load(state, beforeId) {
        if (state.loading || active !== state) return;
        state.loading = true;
        if (!beforeId) state.status.textContent = 'Загрузка чата…';
        try {
            const params = new URLSearchParams({viewport: '1', preview: '1'});
            if (state.messenger) params.set('m', state.messenger);
            if (beforeId) params.set('before_id', String(beforeId));
            const response = await fetch('/contacts/' + encodeURIComponent(state.id)
                + '/messages.json?' + params, {credentials: 'same-origin', signal: state.controller.signal});
            if (!response.ok) throw new Error('Не удалось загрузить чат');
            const data = await response.json();
            if (active !== state) return;
            const messages = Array.isArray(data.messages) ? data.messages : [];
            const oldHeight = state.scroll.scrollHeight;
            const oldTop = state.scroll.scrollTop;
            const fragment = document.createDocumentFragment();
            let lastDate = '';
            for (const message of messages) {
                if (message.date_label && message.date_label !== lastDate) {
                    lastDate = message.date_label;
                    fragment.appendChild(element('div', 'chat-preview-date', lastDate));
                }
                fragment.appendChild(messageRow(message));
            }
            if (beforeId) state.messages.prepend(fragment);
            else state.messages.replaceChildren(fragment);
            state.before = data.has_older ? data.older_before_id : null;
            state.status.textContent = !messages.length && !beforeId ? 'Нет сообщений' : '';
            if (!beforeId) {
                state.scroll.scrollTop = state.scroll.scrollHeight;
                const pin = (data.pinned_messages || [])[0];
                if (pin) {
                    state.pin.hidden = false;
                    state.pin.replaceChildren(element('strong', '', 'Закреплённое сообщение'),
                        element('span', '', pin.text || 'Вложение'));
                }
                if (data.contact?.is_forum && !messages.length) {
                    state.status.textContent = 'Откройте чат, чтобы выбрать тему';
                }
            } else {
                state.scroll.scrollTop = oldTop + state.scroll.scrollHeight - oldHeight;
            }
        } catch (error) {
            if (error.name !== 'AbortError' && active === state) {
                state.status.textContent = 'Не удалось загрузить чат';
            }
        } finally {
            state.loading = false;
        }
    }

    function open(menu, wrap, id, dismiss) {
        if (!menu || !wrap) return false;
        close();
        const root = element('div', 'chat-preview-overlay');
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-modal', 'true');
        root.setAttribute('aria-label', 'Предпросмотр чата');
        const stage = element('div', 'chat-preview-stage');
        const card = element('section', 'chat-preview-card');
        const header = element('div', 'chat-preview-header');
        const title = wrap.querySelector('.contact-row .name');
        header.appendChild(element('strong', '', title?.childNodes[0]?.textContent?.trim() || 'Чат'));
        const pin = element('div', 'chat-preview-pin');
        pin.hidden = true;
        const scroll = element('div', 'chat-preview-scroll');
        scroll.setAttribute('aria-label', 'Сообщения чата');
        scroll.tabIndex = 0;
        const status = element('div', 'chat-preview-status', 'Загрузка чата…');
        status.setAttribute('role', 'status');
        const messages = element('div', 'chat-preview-messages');
        scroll.append(status, messages);
        card.append(header, pin, scroll);
        stage.append(card, menu);
        root.appendChild(stage);
        document.body.appendChild(root);
        menu.classList.add('chat-preview-actions');
        menu.style.removeProperty('left');
        menu.style.removeProperty('top');
        let messenger = '';
        try { messenger = localStorage.getItem('skillwood:active-folder') || ''; } catch (_) {}
        if (!['Telegram', 'Synapse', 'MAX'].includes(messenger)) messenger = '';
        const state = active = {root, menu, id, messenger, pin, scroll, status, messages,
            controller: new AbortController(), loading: false, before: null};
        root.addEventListener('click', event => { if (event.target === root || event.target === stage) dismiss(); });
        scroll.addEventListener('scroll', () => {
            if (scroll.scrollTop < 36 && state.before && !state.loading) load(state, state.before);
        }, {passive: true});
        load(state, null);
        return true;
    }

    window.synapseChatPreview = {
        open, close,
        contains(target) { return !!active?.root.contains(target); },
    };
})();
