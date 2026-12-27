// Shared by chat/album photos and profile pictures. Keep page zoom and scroll
// independent of the picture, including the last finger after a pinch.
window.synapsePhotoGestures = function (box, image, move, close) {
    const mobile = matchMedia('(max-width:767.98px), (pointer:coarse)');
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const clamp = (n, bound) => Math.min(bound, Math.max(-bound, n));
    const distance = (a,b) => Math.hypot(a.clientX-b.clientX, a.clientY-b.clientY);
    let scale = 1, x = 0, y = 0, start, pinch, dismissTimer, blocked = false;

    function reset() {
        clearTimeout(dismissTimer);
        dismissTimer = start = pinch = null;
        x = y = 0;
        scale = 1;
        image.style.transform = image.style.transition = '';
        box.style.backgroundColor = box.style.transition = box.style.opacity = '';
    }
    function paint(drag = 0, animate = false) {
        const transition = animate && !reduced.matches ? '180ms ease-out' : 'none';
        image.style.transition = transition;
        box.style.transition = transition;
        image.style.transform = 'translate3d('+x+'px,'+(y+drag)+'px,0) scale('+scale+')';
        const fade = Math.min(1, Math.abs(drag) / (box.clientHeight * .52));
        box.style.backgroundColor = 'rgba(0,0,0,'+(.92 * (1-fade))+')';
    }
    function pan(px, py) {
        const w = image.naturalWidth || image.offsetWidth;
        const h = image.naturalHeight || image.offsetHeight;
        const fit = Math.min(image.offsetWidth / w, image.offsetHeight / h);
        x = clamp(px, Math.max(0, (w * fit * scale - box.clientWidth) / 2));
        y = clamp(py, Math.max(0, (h * fit * scale - box.clientHeight) / 2));
        paint();
    }
    const control = e => e.target.closest('button,.lb-close,.al-close,.lb-status');
    box.addEventListener('click', e => {
        if (!mobile.matches || control(e)) return;
        const side = e.clientX / box.clientWidth;
        if (!blocked && !dismissTimer && scale === 1 && side > .28 && side < .72) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        if (!blocked && !dismissTimer && scale === 1) move(side <= .28 ? -1 : 1);
    }, true);
    box.addEventListener('pointerdown', () => { blocked = false; });
    box.addEventListener('touchstart', e => {
        if (!mobile.matches || dismissTimer || control(e)) return;
        const [a,b] = e.touches;
        if (b) {
            blocked = true;
            start = null;
            pinch = {distance:distance(a,b) || 1, scale,
                x:(a.clientX+b.clientX)/2 - box.clientWidth/2 - x,
                y:(a.clientY+b.clientY)/2 - box.clientHeight/2 - y};
            paint();
        } else {
            blocked = scale > 1;
            start = {left:a.clientX, top:a.clientY, x, y, drag:0};
        }
    }, {passive:true});
    box.addEventListener('touchmove', e => {
        if (!start && !pinch) return;
        if (e.cancelable) e.preventDefault();
        const [a,b] = e.touches;
        if (pinch && b) {
            scale = Math.min(5, Math.max(1, pinch.scale * distance(a,b) / pinch.distance));
            pan((a.clientX+b.clientX)/2 - box.clientWidth/2 - pinch.x * scale/pinch.scale,
                (a.clientY+b.clientY)/2 - box.clientHeight/2 - pinch.y * scale/pinch.scale);
        } else if (start && !b) {
            const dx = a.clientX-start.left, dy = a.clientY-start.top;
            if (scale > 1) return pan(start.x+dx, start.y+dy);
            if (!start.axis) {
                if (Math.hypot(dx,dy) < 7) return;
                blocked = true;
                start.axis = Math.abs(dy) > Math.abs(dx) ? 'y' : 'x';
            }
            if (start.axis === 'y') paint(start.drag = dy);
        }
    }, {passive:false});
    function finish(e) {
        if (!start && !pinch) return;
        if (blocked && e.cancelable) e.preventDefault();
        const drag = start?.drag || 0;
        start = pinch = null;
        if (e.type === 'touchcancel' || Math.abs(drag) < Math.min(120, box.clientHeight * .18)) {
            if (drag) paint(0, true);
            return;
        }
        paint(Math.sign(drag)*box.clientHeight, true);
        box.style.opacity = '0';
        dismissTimer = setTimeout(close, reduced.matches ? 0 : 180);
    }
    box.addEventListener('touchend', finish, {passive:false});
    box.addEventListener('touchcancel', finish);
    return reset;
};
