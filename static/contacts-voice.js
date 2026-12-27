// A tap switches between voice and video. Only the pointer that started
// the hold may release, lock or discard its recording.
(() => {
    'use strict';
    const icon = window.synapseIcon;
    const RATE = 24000;
    const MODE_KEY = 'skillwood:capture-mode';
    let mode = 'voice';
    let press = null;
    let draft = null;
    try { if (localStorage.getItem(MODE_KEY) === 'video') mode = 'video'; } catch (_) {}

    function syncButtons(root = document) {
        root.querySelectorAll('#composer-voice').forEach(button => {
            const video = mode === 'video';
            button.innerHTML = icon(video ? 'circle-video' : 'mic');
            button.classList.toggle('video-note-mode', video);
            button.dataset.captureMode = mode;
            button.title = video ? 'Удерживайте для кружка' : 'Удерживайте для голосового';
            button.setAttribute('aria-label', button.title);
        });
    }

    function showModeHint(button) {
        const form = button.closest('#composer');
        if (!form) return;
        form.querySelector('.capture-hint')?.remove();
        const hint = document.createElement('span');
        hint.className = 'capture-hint';
        hint.setAttribute('role', 'status');
        hint.textContent = mode === 'video'
            ? 'Удерживайте для кружка. Нажмите для перехода к голосовым.'
            : 'Удерживайте для голосового. Нажмите для перехода к кружкам.';
        form.append(hint);
        setTimeout(() => hint.remove(), 3200);
    }

    function time(seconds) {
        const n = Math.floor(seconds * 10);
        return Math.floor(n / 600) + ':' + String(Math.floor(n / 10) % 60).padStart(2, '0') + ',' + n % 10;
    }

    function action(name, label, glyph, style = '') {
        return '<button type="button" class="voice-action ' + style + '" data-voice-action="'
            + name + '" title="' + label + '" aria-label="' + label + '">' + icon(glyph) + '</button>';
    }
    const removeButton = action('cancel', 'Удалить запись', 'trash', 'danger');
    const sendButton = action('send', 'Отправить', 'send', 'primary');

    // Independent MediaRecorder files have independent container headers.
    // Decode each once at the same rate and append after the selected frames.
    async function appendSegment(d, blob) {
        const Decoder = window.OfflineAudioContext || window.webkitOfflineAudioContext;
        const decoded = await new Decoder(1, 1, RATE).decodeAudioData(await blob.arrayBuffer());
        if (!decoded.length) throw new Error('Empty recording');
        const retained = d.pcm.subarray(d.start, d.end);
        const pcm = new Float32Array(retained.length + decoded.length);
        pcm.set(retained);
        for (let c = 0; c < decoded.numberOfChannels; c++) {
            const channel = decoded.getChannelData(c);
            for (let i = 0; i < channel.length; i++) {
                pcm[retained.length + i] += channel[i] / decoded.numberOfChannels;
            }
        }
        d.pcm = pcm;
        d.cursor = d.start = 0;
        d.end = pcm.length;
    }

    function wav(samples) {
        const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
        function tag(offset, str) {
            for (let i = 0; i < str.length; i++) view.setUint8(offset + i, str.charCodeAt(i));
        }
        tag(0, 'RIFF');
        view.setUint32(4, view.byteLength - 8, true);
        tag(8, 'WAVEfmt ');
        view.setUint32(16, 16, true);
        view.setUint16(20, 1, true);
        view.setUint16(22, 1, true);
        view.setUint32(24, RATE, true);
        view.setUint32(28, RATE * 2, true);
        view.setUint16(32, 2, true);
        view.setUint16(34, 16, true);
        tag(36, 'data');
        view.setUint32(40, samples.length * 2, true);
        for (let i = 0; i < samples.length; i++) {
            const s = Math.max(-1, Math.min(1, samples[i]));
            view.setInt16(44 + 2 * i, Math.round(s * (s < 0 ? 32768 : 32767)), true);
        }
        return new Blob([view], {type: 'audio/wav'});
    }

    function peak(samples, start, end) {
        let level = 0;
        for (let i = start; i < end; i++) level = Math.max(level, Math.abs(samples[i]));
        return Math.sqrt(level);
    }

    function bars(count) {
        return '<span class="voice-wave" aria-hidden="true">' + '<i></i>'.repeat(count) + '</span>';
    }

    function recordingPanel(d) {
        d.form.classList.toggle('voice-locked', d.locked);
        d.panel.classList.remove('voice-preview');
        d.panel.innerHTML = '<span class="voice-rec-dot"></span><span class="voice-rec-time">'
            + time((d.end - d.start) / RATE) + '</span>' + bars(24)
            + (d.locked
                ? removeButton + action('preview', 'Пауза', 'pause') + sendButton
                : '<span class="voice-rec-hint">‹ Сдвиньте влево</span>'
                    + action('lock', 'Вверх для фиксации', 'lock'));
        d.panel.querySelectorAll('[data-voice-action="preview"],[data-voice-action="send"]')
            .forEach(b => b.disabled = !d.rec);
    }

    function startMeter(d) {
        const analyser = d.context.createAnalyser();
        analyser.fftSize = 1024;
        d.input = d.context.createMediaStreamSource(d.stream);
        d.input.connect(analyser);
        const samples = new Float32Array(analyser.fftSize);
        const history = new Float32Array(24);
        const since = performance.now();
        d.timer = setInterval(() => {
            const elapsed = (d.end - d.start) / RATE + (performance.now() - since) / 1000;
            d.panel.querySelector('.voice-rec-time').textContent = time(elapsed);
            analyser.getFloatTimeDomainData(samples);
            const level = peak(samples, 0, samples.length);
            history.copyWithin(0, 1);
            history[history.length - 1] = level;
            d.button.style.setProperty('--level', Math.round(level * 15) + 'px');
            d.panel.querySelectorAll('.voice-wave i').forEach((bar, i) => {
                bar.style.height = 3 + history[i] * 25 + 'px';
            });
        }, 65);
    }

    function stopPlayback(d) {
        cancelAnimationFrame(d.frame);
        if (!d.source) return;
        d.source.onended = null;
        d.source.stop();
        d.source.disconnect();
        d.source = null;
        const button = d.panel.querySelector('[data-voice-action="play"]');
        button.innerHTML = icon('play');
        button.setAttribute('aria-label', button.title = 'Прослушать');
    }

    function position(d) {
        d.panel.style.setProperty('--cursor', 100 * d.cursor / d.pcm.length + '%');
        d.panel.querySelector('.voice-rec-time').textContent =
            time((d.source ? d.cursor - d.start : d.end - d.start) / RATE);
    }

    function togglePlayback(d) {
        if (d.source) {
            stopPlayback(d);
            position(d);
            return;
        }
        d.context.resume().catch(() => {});
        const audio = d.context.createBuffer(1, d.pcm.length, RATE);
        audio.copyToChannel(d.pcm, 0);
        const source = d.source = d.context.createBufferSource();
        source.buffer = audio;
        source.connect(d.context.destination);
        if (d.cursor >= d.end) d.cursor = d.start;
        const offset = d.cursor;
        const since = d.context.currentTime;
        source.onended = () => {
            if (source !== d.source) return;
            stopPlayback(d);
            d.cursor = d.start;
            position(d);
        };
        source.start(0, offset / RATE, (d.end - offset) / RATE);
        const button = d.panel.querySelector('[data-voice-action="play"]');
        button.innerHTML = icon('pause');
        button.setAttribute('aria-label', button.title = 'Пауза');
        function update() {
            d.cursor = Math.min(d.end, offset + Math.floor((d.context.currentTime - since) * RATE));
            position(d);
            d.frame = requestAnimationFrame(update);
        }
        update();
    }

    function updateTrim(d) {
        for (const edge of ['start', 'end']) {
            const handle = d.panel.querySelector('[data-voice-handle="' + edge + '"]');
            d.panel.style.setProperty('--' + edge, 100 * d[edge] / d.pcm.length + '%');
            handle.setAttribute('aria-valuenow', d[edge] / RATE);
            handle.setAttribute('aria-valuetext', time(d[edge] / RATE));
            handle.setAttribute('aria-valuemax', d.pcm.length / RATE);
        }
        d.panel.querySelector('.voice-trim-label').textContent =
            time(d.start / RATE) + ' – ' + time(d.end / RATE);
        position(d);
    }

    function trim(d, edge, frame) {
        stopPlayback(d);
        const min = Math.min(Math.ceil(d.pcm.length / 2), RATE / 5);
        if (edge === 'start') d.start = Math.max(0, Math.min(frame, d.end - min));
        if (edge === 'end') d.end = Math.min(d.pcm.length, Math.max(frame, d.start + min));
        d.cursor = edge ? d.start : Math.max(d.start, Math.min(d.end, frame));
        updateTrim(d);
    }

    function previewPanel(d) {
        d.locked = true;
        d.form.classList.add('voice-locked');
        d.panel.classList.add('voice-preview');
        d.panel.innerHTML = action('play', 'Прослушать', 'play')
            + '<div class="voice-trim-track" data-voice-trim-track>' + bars(56)
            + '<span class="voice-trim-window" data-voice-trim-window></span>'
            + '<span class="voice-cursor"></span>'
            + '<button type="button" role="slider" aria-label="Обрезать начало" data-voice-handle="start"></button>'
            + '<button type="button" role="slider" aria-label="Обрезать конец" data-voice-handle="end"></button>'
            + '</div><span class="voice-rec-time"></span>' + removeButton
            + '<span class="voice-trim-label"></span>' + action('resume', 'Дозаписать', 'mic') + sendButton;
        const track = d.panel.querySelector('.voice-trim-track');
        const wave = track.querySelectorAll('i');
        const step = d.pcm.length / wave.length;
        const levels = Array.from(wave, (_, i) =>
            peak(d.pcm, Math.floor(i * step), Math.floor((i + 1) * step)));
        const scale = 26 / Math.max(.05, ...levels);
        wave.forEach((bar, i) => bar.style.height = 3 + levels[i] * scale + 'px');
        const selected = track.querySelector('.voice-wave').cloneNode(true);
        selected.classList.add('selected');
        track.querySelector('.voice-trim-window').before(selected);
        track.onpointerdown = event => {
            if (!event.isPrimary || event.button !== 0) return;
            event.preventDefault();
            const edge = event.target.dataset.voiceHandle;
            const rect = track.getBoundingClientRect();
            const move = e => {
                if (e.pointerId !== event.pointerId) return;
                trim(d, edge, Math.round((e.clientX - rect.left) / rect.width * d.pcm.length));
            };
            track.setPointerCapture(event.pointerId);
            track.onpointermove = move;
            track.onlostpointercapture = () => { track.onpointermove = null; };
            move(event);
        };
        track.onkeydown = e => {
            const edge = e.target.dataset.voiceHandle;
            if (!edge || !['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
            e.preventDefault();
            trim(d, edge, d[edge] + (e.key === 'ArrowLeft' ? -1 : 1) * RATE / 10);
        };
        updateTrim(d);
    }

    function stopMic(d) {
        clearInterval(d.timer);
        d.input?.disconnect();
        d.stream?.getTracks().forEach(t => t.stop());
        d.stream = null;
        window.__skillwoodClearOutgoingActivity?.();
    }

    function discard(d) {
        if (draft !== d) return;
        draft = null;
        if (d.rec?.state === 'recording') d.rec.stop();
        stopMic(d);
        stopPlayback(d);
        d.context?.close().catch(() => {});
        d.panel.remove();
        d.form.classList.remove('voice-active', 'voice-locked');
        d.button.classList.remove('recording');
        for (const key of ['--level', '--dx', '--dy']) d.button.style.removeProperty(key);
    }

    function recover(d, message) {
        if (draft !== d) return;
        stopMic(d);
        d.rec = null;
        d.busy = false;
        if (d.pcm.length) previewPanel(d);
        else discard(d);
        window.confirmDialog?.({
            title: 'Голосовое сообщение', text: message, okLabel: 'Закрыть', cancelLabel: 'Отмена',
        });
    }

    async function record(d) {
        stopPlayback(d);
        d.busy = true;
        recordingPanel(d);
        try {
            const Context = window.AudioContext || window.webkitAudioContext;
            if (!d.context) d.context = new Context();
            d.context.resume().catch(() => {});
            const stream = await navigator.mediaDevices.getUserMedia({audio: {channelCount: 1}});
            if (draft !== d) {
                stream.getTracks().forEach(t => t.stop());
                return;
            }
            d.stream = stream;
            const mimeType = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus']
                .find(type => MediaRecorder.isTypeSupported?.(type));
            const recorder = d.rec = new MediaRecorder(stream, mimeType ? {mimeType} : {});
            const parts = [];
            recorder.ondataavailable = e => { if (e.data.size) parts.push(e.data); };
            recorder.onstop = () => {
                if (draft !== d || d.rec !== recorder) return;
                d.rec = null;
                stopMic(d);
                finish(d, new Blob(parts, {type: recorder.mimeType || parts[0]?.type}));
            };
            recorder.onerror = () => {
                if (d.rec === recorder) recover(d, 'Запись прервалась. Попробуйте ещё раз.');
            };
            startMeter(d);
            recorder.start();
            d.busy = false;
            recordingPanel(d);
            window.__skillwoodSetOutgoingActivity?.('recording_voice', true);
        } catch (_) {
            recover(d, 'Не удалось начать запись. Проверьте доступ к микрофону.');
        }
    }

    function stopRecording(d, send) {
        if (d.busy || !d.rec) return;
        d.busy = true;
        d.send = send;
        if (d.rec.state === 'recording') d.rec.stop();
    }

    async function finish(d, blob) {
        d.busy = true;
        d.locked = true;
        d.panel.querySelectorAll('button:not(.danger)').forEach(b => b.disabled = true);
        const send = d.send;
        d.send = false;
        // Keep a single unedited take in the browser's compressed format.
        if (send && !d.pcm.length && blob.size) return upload(d, blob);
        try {
            await appendSegment(d, blob);
        } catch (_) {
            recover(d, 'Не удалось обработать последний фрагмент. Запишите его ещё раз.');
            return;
        }
        if (draft !== d) return;
        d.busy = false;
        if (send) upload(d);
        else previewPanel(d);
    }

    function upload(d, blob = wav(d.pcm.subarray(d.start, d.end))) {
        const form = d.form;
        if (!form.isConnected || draft !== d) return;
        const key = window.__skillwoodMakeClientSendKey('voice');
        discard(d);
        window.__skillwoodQueueVoiceUpload(form, blob, key);
    }

    function begin(button) {
        const form = button.closest('#composer');
        if (!form || !form.isConnected) return;
        const panel = document.createElement('div');
        panel.className = 'voice-rec-panel';
        form.append(panel);
        form.classList.add('voice-active');
        button.classList.add('recording');
        const d = draft = {button, form, panel, pcm: new Float32Array(), start: 0, end: 0, locked: false};
        panel.onclick = e => {
            const name = e.target.closest('[data-voice-action]')?.dataset.voiceAction;
            if (!name || draft !== d) return;
            if (name === 'cancel') return discard(d);
            if (name === 'lock') {
                d.locked = true;
                recordingPanel(d);
                return;
            }
            if (d.busy) return;
            if (name === 'preview') stopRecording(d, false);
            if (name === 'resume') record(d);
            if (name === 'play') togglePlayback(d);
            if (name === 'send') d.rec ? stopRecording(d, true) : upload(d);
        };
        record(d);
    }

    document.addEventListener('contextmenu', e => {
        if (e.target.closest('#composer-voice,.voice-rec-panel')) e.preventDefault();
    });
    document.addEventListener('pointerdown', e => {
        const button = e.target.closest('#composer-voice');
        if (!button || e.button !== 0 || !e.isPrimary || button.disabled) return;
        e.preventDefault();
        if (press || draft || window.synapseRound?.active) return;
        try { button.setPointerCapture(e.pointerId); } catch (_) {}
        press = {event:e, button, held:false, moved:false, timer:setTimeout(() => {
            button.closest('#composer')?.querySelector('.capture-hint')?.remove();
            press.held = true;
            if (mode === 'video') window.synapseRound?.start(button, e);
            else begin(button);
        }, 260)};
    });
    document.addEventListener('pointermove', e => {
        if (press?.event.pointerId !== e.pointerId) return;
        const dx = e.clientX - press.event.clientX;
        const dy = e.clientY - press.event.clientY;
        if (!press.held) {
            if (Math.hypot(dx, dy) > 14) press.moved = true;
            return;
        }
        if (mode === 'video') return window.synapseRound?.move(e);
        const d = draft;
        if (!d || d.locked) return;
        d.button.style.setProperty('--dx', Math.min(0, dx) + 'px');
        d.button.style.setProperty('--dy', Math.min(0, dy) + 'px');
        if (dx <= -92) discard(d);
        else if (dy <= -56) {
            d.locked = true;
            recordingPanel(d);
        }
    });
    document.addEventListener('pointerup', e => {
        if (press?.event.pointerId !== e.pointerId) return;
        const {timer, held, moved, button} = press;
        clearTimeout(timer);
        press = null;
        e.preventDefault();
        if (!held) {
            if (moved) return;
            mode = mode === 'voice' ? 'video' : 'voice';
            try { localStorage.setItem(MODE_KEY, mode); } catch (_) {}
            syncButtons();
            showModeHint(button);
        } else if (mode === 'video') window.synapseRound?.end(e);
        else if (draft && !draft.locked) {
            if (draft.rec) stopRecording(draft, true);
            else discard(draft);
        }
    });
    function cancel() {
        clearTimeout(press?.timer);
        press = null;
        if (draft) discard(draft);
        window.synapseRound?.cancel();
    }
    document.addEventListener('pointercancel', e => {
        if (press?.event.pointerId === e.pointerId) cancel();
    });
    window.addEventListener('pagehide', cancel);
    window.__skillwoodCancelVoiceDraft = cancel;
    window.__skillwoodSyncVoiceMode = syncButtons;
    syncButtons();
})();
