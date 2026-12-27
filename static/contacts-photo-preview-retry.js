/* Retry busy Telegram thumbnails without queuing HTTP workers on the server. */
(() => {
    'use strict';
    const jobs = new Map(), permanent = new Map();
    let timer = 0, running = false;

    function previewUrl(img) {
        if (!(img instanceof HTMLImageElement)) return null;
        try {
            const url = new URL(img.currentSrc || img.src, location.href);
            if (url.origin !== location.origin ||
                !/^\/messages\/\d+\/telegram-media\/preview$/.test(url.pathname)) return null;
            return url.href;
        } catch (_) { return null; }
    }
    function visible(img) {
        if (!img.isConnected || img.hidden) return false;
        const bounds = img.getBoundingClientRect();
        return bounds.width > 0 && bounds.height > 0 && bounds.bottom >= -150 &&
            bounds.top <= innerHeight + 150 && bounds.right >= 0 && bounds.left <= innerWidth;
    }
    function schedule(delay = 250) {
        if (timer || running || !jobs.size || document.hidden) return;
        timer = setTimeout(() => { timer = 0; pump(); }, delay);
    }
    function add(img) {
        const url = previewUrl(img);
        if (!url || !img.isConnected || (permanent.get(url) || 0) > Date.now()) return;
        let job = jobs.get(url);
        if (!job) {
            job = {url, images: new Set(), due: Date.now() + 400, failures: 0};
            jobs.set(url, job);
        }
        job.images.add(img);
        observer?.observe(img);
        schedule();
    }
    const observer = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
        if (entries.some(entry => entry.isIntersecting)) schedule(10);
    }, {rootMargin:'150px'}) : null;

    async function pump() {
        if (running || document.hidden) return;
        let chosen = null, earliest = Infinity;
        for (const [url, job] of jobs) {
            for (const img of job.images) {
                if (!img.isConnected || previewUrl(img) !== url) {
                    observer?.unobserve(img);
                    job.images.delete(img);
                }
            }
            if (!job.images.size) { jobs.delete(url); continue; }
            if (![...job.images].some(visible)) continue;
            if (job.due <= Date.now()) { chosen = job; break; }
            earliest = Math.min(earliest, job.due);
        }
        if (!chosen) {
            if (earliest !== Infinity) schedule(Math.max(100, earliest - Date.now()));
            return;
        }
        running = true;
        const controller = new AbortController();
        const deadline = setTimeout(() => controller.abort(), 20000);
        try {
            const response = await fetch(chosen.url, {credentials:'same-origin', signal:controller.signal,
                headers:{'X-Preview-Retry':'1'}});
            if (response.ok) {
                // Consume the response so the private HTTP cache can supply
                // the subsequent img request without another Telegram fetch.
                await response.blob();
                jobs.delete(chosen.url);
                for (const img of chosen.images) {
                    observer?.unobserve(img);
                    if (img.isConnected && previewUrl(img) === chosen.url && !img.naturalWidth) {
                        img.src = chosen.url;
                    }
                }
            } else if (response.status < 500 && response.status !== 429) {
                jobs.delete(chosen.url);
                permanent.set(chosen.url, Date.now() + 300000);
                for (const img of chosen.images) observer?.unobserve(img);
            } else {
                const retry = Math.max(2, Math.min(20, Number(response.headers.get('Retry-After')) || 0));
                chosen.failures++;
                chosen.due = Date.now() + Math.max(retry * 1000, Math.min(20000, 1000 * 2 ** Math.min(chosen.failures, 4)));
            }
        } catch (_) {
            chosen.failures++;
            chosen.due = Date.now() + Math.min(20000, 1000 * 2 ** Math.min(chosen.failures, 4));
        } finally {
            clearTimeout(deadline);
            running = false;
            schedule();
        }
    }
    // Image errors do not bubble, so capture them at the document level.
    document.addEventListener('error', event => add(event.target), true);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) schedule(10); });
    // Catch fast failures on dynamically inserted nodes and already-complete
    // images. Successful and not-yet-loaded images are ignored.
    function scan(root) {
        if (root instanceof HTMLImageElement && root.complete && !root.naturalWidth) add(root);
        root.querySelectorAll?.('img').forEach(img => { if (img.complete && !img.naturalWidth) add(img); });
    }
    function scanDocument() { scan(document); }
    new MutationObserver(records => {
        for (const record of records) for (const node of record.addedNodes) {
            if (node.nodeType === 1) scan(node);
        }
    }).observe(document.documentElement, {subtree:true, childList:true});
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', scanDocument, {once:true});
    else scanDocument();
})();
