/* Photo drafts share the chat composer and its upload/retry queue. */
(() => {
    'use strict';
    const icon = name => window.synapseIcon(name);
    const paths = {
        adjust: 'M3 7h3m6 0h9M3 17h9m6 0h3M12 7a3 3 0 1 1-6 0 3 3 0 1 1 6 0M18 17a3 3 0 1 1-6 0 3 3 0 1 1 6 0',
        flip: 'M12 3v18M9 5v14H2zM15 5v14h7z',
        arrow: 'M4 20 20 4M8 4h12v12',
        marker: 'm4 14 11-11 6 6-11 11zM3 21h7m-2-9 5 5',
        erase: 'm3 14 11-11 7 7-11 11H9zM8 10l7 7m-6 4h12',
        text: 'M4 7V4h16v3m-8-3v16m-4 0h8',
    };
    function glyph(name) {
        return paths[name]
            ? `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="${paths[name]}"/></svg>`
            : icon(name);
    }
    const button = (action, label, content, attr = '') =>
        `<button type="button" aria-label="${label}" title="${label}" ${action} ${attr}>${content}</button>`;
    const media = (action, label, content, attr) =>
        button(`data-media-action="${action}"`, label, content, attr);
    const tool = (id, label, name) =>
        media('edit', label, glyph(name), `data-tool="${id}"`);
    const mobile = () => matchMedia('(max-width:767.98px), (pointer:coarse)').matches;
    const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
    let active = null;
    function fitViewport() {
        const vp = window.visualViewport;
        if (!vp) return;
        for (const root of document.querySelectorAll('.photo-draft.open,.photo-editor')) {
            root.style.top = vp.offsetTop + 'px';
            root.style.height = vp.height + 'px';
        }
    }
    window.visualViewport?.addEventListener('resize', fitViewport);
    window.visualViewport?.addEventListener('scroll', fitViewport);

    function mount(root) {
        root.classList.add('photo-draft');
        root.innerHTML = `<div class="media-draft-shell" role="dialog" aria-modal="true" aria-label="Предпросмотр вложений">
            <div class="pe-row pe-head"><strong data-media-title></strong>
                ${media('add', 'Добавить вложения', glyph('plus'))}
                ${media('select', 'Выбрать для отправки', '<b></b>')}
            </div>
            <div class="media-draft-preview"></div>
            <div class="media-draft-thumbs"></div>
            <label class="media-draft-caption">
                <textarea rows="1" data-media-caption aria-label="Подпись" placeholder="Добавить подпись…"></textarea>
            </label>
            <div class="pe-row">
                ${media('back', 'Назад', glyph('chevron-left'))}
                <div class="pe-tools">
                    ${tool('crop', 'Кадрирование', 'crop')}
                    ${tool('draw', 'Разметка', 'pencil')}
                    ${tool('adjust', 'Настройки изображения', 'adjust')}
                    ${media('hd', 'Высокое качество', '<b>HD</b>')}
                </div>
                ${media('send', 'Отправить', glyph('send'))}
            </div>
        </div>`;
        const preview = root.querySelector('.media-draft-preview');
        let start = null;
        preview.onpointerdown = e => { start = e; };
        preview.onpointerup = e => {
            if (!start || Math.abs(e.clientX - start.clientX) < 48 ||
                    Math.abs(e.clientY - start.clientY) > 40) return;
            const current = root.querySelector('.media-draft-thumb.active');
            (e.clientX > start.clientX ? current.previousElementSibling
                : current.nextElementSibling)?.click();
        };
    }

    function refresh(root, items, index, name, maxBytes) {
        const get = selector => root.querySelector(selector);
        const item = items[index];
        const image = item.file.type.startsWith('image/');
        const selected = items.filter(entry => !entry.excluded);
        get('[data-media-title]').textContent = '↑ ' + (name || 'Вложения');
        get('.media-draft-remove')?.remove();
        const video = get('.md-main:is(video)');
        if (video) video.controls = true;
        get('.pe-tools').hidden = !image;
        const quality = get('[data-media-action="hd"]');
        quality.disabled = item.file.size > maxBytes;
        quality.setAttribute('aria-pressed', !!item.hd);
        quality.title = quality.disabled ? 'Фото превышает лимит загрузки'
            : (item.hd ? 'HD · без дополнительного сжатия' : 'Включить HD');
        const check = get('[data-media-action="select"]');
        check.setAttribute('aria-pressed', !item.excluded);
        check.firstElementChild.textContent = item.excluded ? '' : selected.indexOf(item) + 1;
        get('[data-media-action="send"]').disabled = !selected.length;
        root.querySelectorAll('[data-media-thumb]').forEach((thumb, i) => {
            thumb.classList.toggle('pe-excluded', !!items[i].excluded);
            thumb.setAttribute('aria-label', 'Вложение ' + (i + 1));
        });
        requestAnimationFrame(() => {
            fitViewport();
            get('.media-draft-thumb.active')?.scrollIntoView({block: 'nearest', inline: 'nearest'});
        });
    }

    function surface(width, height) {
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(width));
        canvas.height = Math.max(1, Math.round(height));
        return canvas;
    }

    // Sample one scanline at a time through the inverse projective transform.
    // The narrower end determines the zoom so no empty wedges enter the frame.
    function perspective(input, amount, horizontal) {
        if (!amount) return input;
        const {width: w, height: h} = input;
        const output = surface(w, h);
        const ctx = output.getContext('2d');
        const k = amount / 100;
        const count = horizontal ? w : h;
        for (let i = 0; i < count; i++) {
            const t = (2 * i + 1) / count - 1;
            const d = 1 + k * t;
            const scale = (1 - Math.abs(k)) / d;
            const p = clamp(((t + k) / d + 1) * count / 2 - .5, 0, count - 1);
            if (horizontal) ctx.drawImage(input, p, h * (1-scale)/2, 1, h*scale, i, 0, 1, h);
            else ctx.drawImage(input, w * (1-scale)/2, p, w*scale, 1, 0, i, w, 1);
        }
        input.width = 0;
        return output;
    }

    function transform(image, state, maxSide) {
        const scale = Math.min(1, maxSide / Math.max(image.naturalWidth, image.naturalHeight));
        const w = image.naturalWidth * scale, h = image.naturalHeight * scale;
        const swapped = state.turn % 2;
        const base = surface(swapped ? h : w, swapped ? w : h);
        const ctx = base.getContext('2d');
        const radians = state.horizon * Math.PI / 180;
        const zoom = Math.cos(radians) + Math.abs(Math.sin(radians)) * Math.max(w/h, h/w);
        ctx.save();
        ctx.translate(base.width / 2, base.height / 2);
        ctx.rotate(radians);
        ctx.scale(state.flip ? -zoom : zoom, zoom);
        ctx.rotate(state.turn * Math.PI / 2);
        ctx.drawImage(image, -w / 2, -h / 2, w, h);
        ctx.restore();
        return perspective(perspective(base, state.vertical, false), state.horizontal, true);
    }

    // Safari versions without CanvasRenderingContext2D.filter use this same
    // pixel path for both the live preview and the exported file.
    function adjust(canvas, state) {
        const ctx = canvas.getContext('2d');
        const pixels = ctx.getImageData(0, 0, canvas.width, canvas.height);
        const data = pixels.data;
        const contrast = 1 + state.contrast / 100;
        const sat = 1 + state.saturation / 100;
        const delta = 128 * (1 - contrast) + state.brightness * 1.5;
        for (let i = 0; i < data.length; i += 4) {
            const gray = data[i]*.299 + data[i+1]*.587 + data[i+2]*.114;
            const bias = gray * (1 - sat) * contrast + delta;
            for (let j = i; j < i + 3; j++) data[j] = data[j] * sat * contrast + bias;
        }
        ctx.putImageData(pixels, 0, 0);
    }

    function paint(canvas, marks) {
        const ctx = canvas.getContext('2d');
        const {width: w, height: h} = canvas;
        ctx.clearRect(0, 0, w, h);
        // Only the transparent overlay is erased, never the underlying photo.
        for (const {kind, color, size, points, text} of marks) {
            const [x,y] = points[0];
            const thick = size * Math.min(w,h) / 360;
            ctx.save();
            ctx.lineCap = ctx.lineJoin = 'round';
            ctx.strokeStyle = ctx.fillStyle = color;
            ctx.lineWidth = thick;
            if (kind === 'text') {
                ctx.font = `bold ${Math.max(14 * Math.min(w,h) / 360, thick * 4)}px sans-serif`;
                ctx.textBaseline = 'middle';
                ctx.textAlign = 'center';
                ctx.shadowColor = '#000';
                ctx.shadowBlur = thick / 2;
                const margin = Math.min(ctx.measureText(text).width / 2, w * .49);
                ctx.fillText(text, clamp(x*w, margin, w-margin), y*h, w*.98);
            } else {
                if (kind === 'erase') ctx.globalCompositeOperation = 'destination-out';
                if (kind === 'marker') ctx.globalAlpha = .42;
                if (kind === 'marker' || kind === 'erase') ctx.lineWidth *= 3;
                ctx.beginPath();
                ctx.moveTo(x*w, y*h);
                ctx.lineTo(x*w+.01, y*h);
                if (kind === 'arrow') {
                    const [a,b] = points[points.length-1];
                    const angle = Math.atan2((b-y)*h, (a-x)*w);
                    ctx.lineTo(a*w, b*h);
                    for (const theta of [angle-.55, angle+.55]) {
                        ctx.moveTo(a*w,b*h);
                        ctx.lineTo(a*w-4*thick*Math.cos(theta), b*h-4*thick*Math.sin(theta));
                    }
                } else for (const [a,b] of points) ctx.lineTo(a*w,b*h);
                ctx.stroke();
            }
            ctx.restore();
        }
    }

    const names = {crop: 'Кадрирование', draw: 'Разметка', adjust: 'Настройки'};
    const sliders = {
        crop: [['horizon','Горизонт',45],['vertical','Перспектива ↕',30],['horizontal','Перспектива ↔',30]],
        adjust: [['brightness','Яркость',80],['contrast','Контраст',100],['saturation','Насыщенность',100]]
    };
    const tools = [['pencil','Карандаш'],['arrow','Стрелка'],['marker','Маркер'],['erase','Ластик'],['text','Текст']];
    const palette = ['#ff453a','#ff9500','#ffd60a','#30d158','#5ce1e6','#0a84ff','#bf5af2','#ffffff'];
    const action = (id, label, content) => button(`data-act="${id}"`, label, content);
    function panel(mode) {
        if (mode === 'draw') return `
            <div class="pe-row">
                <input aria-label="Цвет" type="color" value="${palette[0]}">
                <input aria-label="Толщина" type="range" min="1" max="22" value="5">
            </div>
            <div class="pe-row pe-palette">
                ${palette.map(c => button(`data-color="${c}"`, c, `<i style="background:${c}"></i>`)).join('')}
            </div>`;
        return `<div class="pe-options">
            ${sliders[mode].map(([id,label]) => button(`data-option="${id}"`,label,label)).join('')}
            </div><div class="pe-row"><input type="range" value="0"><output></output></div>`;
    }

    function controls(mode) {
        if (mode === 'draw') return tools.map(([id,label]) =>
            button(`data-kind="${id}"`,label,glyph(id))).join('');
        if (mode === 'adjust') return action('reset','Сбросить','Сбросить');
        return action('rotate','Повернуть',glyph('rotate')) + action('flip','Отразить',glyph('flip')) +
            `<select aria-label="Пропорции"><option value="0">Своб.</option>
            ${['1:1','4:3','3:4','16:9','9:16','3:2','2:3'].map(r => `<option>${r}</option>`).join('')}</select>`;
    }

    function open(file, mode, maxBytes) {
        if (active) return Promise.resolve(null);
        return new Promise(resolve => {
            const root = document.createElement('div');
            root.className = 'photo-editor';
            root.setAttribute('role','dialog');
            root.setAttribute('aria-modal','true');
            root.setAttribute('aria-label',names[mode]);
            root.innerHTML = `<div class="pe-row pe-head">
                ${mode === 'draw' ? action('undo','Отменить шаг',glyph('undo')) +
                    action('clear','Очистить всё','Очистить всё') : `<strong>${names[mode]}</strong>`}
                </div>
                <div class="pe-stage"><div class="pe-picture">
                    <canvas></canvas><canvas class="pe-overlay"></canvas>
                    <div class="pe-frame" ${mode === 'crop' ? '' : 'hidden'}><i></i><i></i><i></i><i></i></div>
                </div></div>
                <div class="pe-message" role="status"></div>
                <div class="pe-controls">
                    ${panel(mode)}
                    <div class="pe-row">${action('cancel','Отменить правку',glyph('close'))}
                        <div class="pe-tools">${controls(mode)}</div>
                        ${action('apply','Применить',glyph('check'))}
                    </div>
                </div>`;
            document.body.appendChild(root);
            const get = selector => root.querySelector(selector);
            const img = new Image();
            const url = URL.createObjectURL(file);
            const stage = get('.pe-stage'), picture = get('.pe-picture');
            const preview = get('canvas'), overlay = get('.pe-overlay');
            const slider = get('input[type="range"]'), message = get('.pe-message');
            const save = get('[data-act="apply"]');
            const initial = {turn:0, flip:false, horizon:0, vertical:0, horizontal:0,
                contrast:0, brightness:0, saturation:0};
            const state = {...initial};
            let ready = false, drawing = null, kind = 'pencil', frame = 0, ratio = 0;
            let marks = [], option, rect, drag = null;
            save.disabled = true;

            function finish(result) {
                if (active !== finish) return;
                active = null;
                cancelAnimationFrame(frame);
                observer.disconnect();
                document.removeEventListener('keydown', onKey, true);
                URL.revokeObjectURL(url);
                preview.width = overlay.width = 0;
                root.remove();
                resolve(result);
            }
            active = finish;
            function onKey(e) {
                if (e.key === 'Escape') {
                    e.preventDefault();
                    e.stopImmediatePropagation();
                    finish(null);
                }
            }
            document.addEventListener('keydown', onKey, true);
            function layout() {
                const f = Math.min(stage.clientWidth/preview.width, stage.clientHeight/preview.height);
                picture.style.width = preview.width*f + 'px';
                picture.style.height = preview.height*f + 'px';
            }
            const observer = new ResizeObserver(layout);
            observer.observe(stage);
            fitViewport();

            function showRect() {
                const {x,y,w,h} = rect;
                Object.assign(get('.pe-frame').style, {
                    left:x*100+'%', top:y*100+'%', width:w*100+'%', height:h*100+'%'
                });
            }
            function cropRatio() {
                // Use the source dimensions, not the rounded preview pixels.
                const aspect = img.naturalWidth / img.naturalHeight;
                return state.turn % 2 ? ratio * aspect : ratio / aspect;
            }
            function resetRect() {
                const r = cropRatio();
                const w = r ? Math.min(1,r) : 1, h = r ? Math.min(1,1/r) : 1;
                rect = {x:(1-w)/2, y:(1-h)/2, w,h};
                showRect();
            }
            function render() {
                if (!ready) return;
                const base = transform(img, state, 1024);
                preview.width = overlay.width = base.width;
                preview.height = overlay.height = base.height;
                if (mode === 'adjust') adjust(base, state);
                preview.getContext('2d').drawImage(base,0,0);
                base.width = 0;
                layout();
                if (mode === 'crop' && !rect) resetRect();
            }
            function redraw() {
                cancelAnimationFrame(frame);
                frame = requestAnimationFrame(mode === 'draw' ? () => {
                    paint(overlay, marks);
                    get('[data-act="undo"]').disabled = !marks.length;
                    get('[data-act="clear"]').disabled = !marks.length;
                } : render);
            }

            function selectKind(id) {
                kind = id;
                root.querySelectorAll('[data-kind]').forEach(el =>
                    el.setAttribute('aria-pressed', el.dataset.kind === kind));
                message.textContent = kind === 'text' ? 'Коснитесь фото, чтобы добавить текст' : '';
            }
            function selectOption(id) {
                option = id;
                const [,label,max] = sliders[mode].find(([key]) => key === id);
                slider.setAttribute('aria-label',label);
                slider.min = -max;
                slider.max = max;
                slider.value = state[id];
                get('output').textContent = state[id] + (id === 'horizon' ? '°' : '');
                root.querySelectorAll('[data-option]').forEach(el =>
                    el.setAttribute('aria-pressed', el.dataset.option === id));
            }
            if (mode === 'draw') {
                selectKind(kind);
                redraw();
            } else {
                selectOption(sliders[mode][0][0]);
                slider.oninput = () => {
                    state[option] = Number(slider.value);
                    selectOption(option);
                    redraw();
                };
            }
            if (mode === 'crop') get('select').onchange = e => {
                const [a,b] = e.target.value.split(':').map(Number);
                ratio = a ? a/b : 0;
                resetRect();
            };

            function point(e) {
                const b = picture.getBoundingClientRect();
                return [clamp((e.clientX-b.left)/b.width,0,1), clamp((e.clientY-b.top)/b.height,0,1)];
            }
            picture.onpointerdown = e => {
                if (!ready || !e.isPrimary || mode === 'adjust') return;
                e.preventDefault();
                const [x,y] = point(e);
                if (mode === 'crop') {
                    const {x:l,y:t,w,h} = rect;
                    const mx = Math.min(24/picture.clientWidth, w/3);
                    const my = Math.min(24/picture.clientHeight, h/3);
                    const dx = x < l+mx ? -1 : x > l+w-mx ? 1 : 0;
                    const dy = y < t+my ? -1 : y > t+h-my ? 1 : 0;
                    drag = {x,y,dx,dy,start:rect};
                } else {
                    const text = kind === 'text' ? window.prompt('Текст на фото')?.trim() : '';
                    if (kind === 'text' && !text) return;
                    drawing = {kind, text, color:get('[type="color"]').value,
                        size:Number(slider.value), points:[[x,y]]};
                    marks.push(drawing);
                    redraw();
                    if (kind === 'text') { drawing = null; return; }
                }
                picture.setPointerCapture(e.pointerId);
            };
            picture.onpointermove = e => {
                if (!e.isPrimary || (!drag && !drawing)) return;
                const [x,y] = point(e);
                if (drawing) {
                    drawing.points.push([x,y]);
                    redraw();
                    return;
                }
                const {dx,dy,start:s} = drag;
                if (!dx && !dy) {
                    rect = {...s, x:clamp(s.x+x-drag.x,0,1-s.w), y:clamp(s.y+y-drag.y,0,1-s.h)};
                } else {
                    const ax = dx < 0 ? s.x+s.w : s.x, ay = dy < 0 ? s.y+s.h : s.y;
                    const maxW = dx < 0 ? ax : 1-ax, maxH = dy < 0 ? ay : 1-ay;
                    let w = Math.min(maxW, Math.max(.07,s.w + dx*(x-drag.x)));
                    let h = Math.min(maxH, Math.max(.07,s.h + dy*(y-drag.y)));
                    if (ratio) {
                        const r = cropRatio();
                        w = Math.min(maxW,maxH*r,dx ? w : h*r);
                        h = w/r;
                    }
                    rect = {x:dx<0 ? ax-w : ax, y:dy<0 ? ay-h : ay,w,h};
                }
                showRect();
            };
            picture.onpointerup = picture.onpointercancel = picture.onlostpointercapture =
                () => { drag = drawing = null; };

            async function apply() {
                if (save.disabled) return;
                const fullFrame = !rect || (rect.w === 1 && rect.h === 1);
                if (!marks.length && fullFrame &&
                        Object.keys(initial).every(key => state[key] === initial[key])) {
                    finish(null);
                    return;
                }
                save.disabled = true;
                let output;
                try {
                    const base = transform(img,state,3072);
                    const {width:w, height:h} = base;
                    output = base;
                    if (mode === 'crop') {
                        const r = rect;
                        output = surface(w*r.w,h*r.h);
                        output.getContext('2d').drawImage(base,w*r.x,h*r.y,w*r.w,h*r.h,
                            0,0,output.width,output.height);
                        base.width = 0;
                    } else if (mode === 'draw') {
                        const layer = surface(w,h);
                        paint(layer,marks);
                        base.getContext('2d').drawImage(layer,0,0);
                        layer.width = 0;
                    } else adjust(base,state);
                    const png = file.type === 'image/png';
                    const blob = await new Promise(done =>
                        output.toBlob(done,png ? 'image/png' : 'image/jpeg',.95));
                    if (!blob || blob.size > maxBytes) throw new Error();
                    const name = file.name.replace(/(?:-edited)?\.[^.]+$/, '');
                    finish(new File([blob],name+'-edited'+(png ? '.png' : '.jpg'),{type:blob.type}));
                } catch {
                    message.textContent = 'Не удалось сохранить фото. Попробуйте уменьшить кадр.';
                    save.disabled = false;
                } finally {
                    if (output) output.width = 0;
                }
            }

            root.onclick = e => {
                const btn = e.target.closest('button');
                if (!btn) return;
                const {act,kind:id,option:key,color} = btn.dataset;
                if (act === 'cancel') return finish(null);
                if (!ready) return;
                if (act === 'apply') return apply();
                if (id) return selectKind(id);
                if (key) return selectOption(key);
                if (color) { get('[type="color"]').value = color; return; }
                if (act === 'rotate') { state.turn = (state.turn + 1) % 4; rect = null; }
                if (act === 'flip') state.flip = !state.flip;
                if (act === 'reset') { Object.assign(state, initial); selectOption(option); }
                if (act === 'undo') marks.pop();
                if (act === 'clear') marks = [];
                redraw();
            };
            img.onerror = () => { message.textContent = 'Не удалось открыть это изображение'; };
            img.onload = () => {
                if (active !== finish) return;
                ready = true;
                render();
                save.disabled = false;
            };
            img.src = url;
        });
    }

    function close(root) {
        if (active) active(null);
        root.querySelector('.media-draft-preview').replaceChildren();
        root.querySelector('.media-draft-thumbs').replaceChildren();
    }
    window.contactsEditor = { mobile, mount, refresh, open, close };
})();
