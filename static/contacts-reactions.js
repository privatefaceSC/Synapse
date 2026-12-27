// The server supplies the exact Telegram emoticons. Ignore presentation
// selectors only for matching local search terms and the user's active chip.
(() => {
    'use strict';
    const {$, api, icon} = window.mobileChats;
    const normalize = s => (s || '').replace(/\ufe0f/g, '').toLowerCase().replace(/ё/g, 'е');
    const groups = [
        ['Эмоции', {
            '😁':'улыбка радость', '🤣':'смех смешно', '😂':'смех слезы', '😢':'грусть слеза',
            '😭':'плач грусть слезы', '😱':'страх ужас', '🤯':'взрыв шок', '😮':'удивление',
            '🤔':'думаю вопрос', '🤬':'злость мат', '😡':'злость', '😐':'безразличие',
            '🥱':'зевок скука', '😴':'сон', '🤮':'тошнота', '🤩':'восторг звезды',
            '🤗':'объятия', '😎':'круто очки', '🤓':'умник очки', '🤨':'сомнение',
            '😏':'ухмылка', '😈':'дьявол', '😇':'ангел', '🤡':'клоун', '😨':'страх',
            '🙈':'обезьяна стыд', '😳':'смущение', '🥴':'опьянение', '🫡':'честь',
        }],
        ['Любовь', {
            '❤':'сердце любовь', '❤‍🔥':'сердце огонь страсть', '💔':'разбитое сердце',
            '🥰':'люблю сердца', '😍':'любовь влюблен', '😘':'поцелуй', '💋':'поцелуй губы',
            '💘':'сердце стрела', '💯':'сто процентов', '🔥':'огонь пламя',
        }],
        ['Жесты', {
            '👍':'палец вверх лайк да', '👎':'палец вниз дизлайк нет', '👏':'аплодисменты хлопки',
            '🙏':'спасибо молитва', '👌':'ок хорошо', '🤝':'рукопожатие', '✍':'пишу',
            '🤷':'не знаю', '🤷‍♂':'не знаю', '🤷‍♀':'не знаю', '💪':'сила', '🖕':'средний палец',
        }],
        ['Праздник', {
            '🎉':'ура праздник хлопушка', '🎄':'елка новый год', '🎅':'дед мороз',
            '🎃':'тыква хэллоуин', '🎁':'подарок', '🍾':'шампанское', '🏆':'кубок победа',
            '🥳':'вечеринка', '🎂':'торт день рождения', '☃':'снеговик',
        }],
        ['Другие', {
            '🍌':'банан', '🍓':'клубника', '🌭':'хот дог', '🐳':'кит', '🦄':'единорог',
            '🗿':'статуя моаи', '👀':'глаза', '💩':'какашка', '⚡':'молния', '💊':'таблетка',
            '🕊':'голубь мир', '👻':'призрак', '👾':'монстр', '🆒':'круто', '🌚':'луна',
        }],
    ];

    window.mobileChats.mountReactions = async (menu, pop, panel, row) => {
        const mine = $('.reaction-chip.mine', row)?.dataset.emoji;
        panel.textContent = 'Загрузка реакций…';
        let items;
        try {
            ({items} = await api('/messages/' + row.dataset.messageId + '/reaction-options.json'));
        } catch {
            if (!panel.isConnected) return;
            const retry = document.createElement('button');
            retry.type = 'button';
            retry.textContent = 'Загрузить реакции ещё раз';
            retry.onclick = () => window.mobileChats.mountReactions(menu, pop, panel, row);
            panel.replaceChildren(retry);
            return;
        }
        if (!panel.isConnected) return;
        if (!items.length) return panel.remove();

        panel.innerHTML = '<div class="rp-header"><div class="rp-quick"></div>' +
            '<input type="search" aria-label="Поиск реакций" placeholder="Поиск реакций" autocomplete="off">' +
            '<button type="button" class="rp-toggle" aria-label="Ещё реакции" aria-expanded="false">' +
            icon('chevron-right') + '</button></div><div class="rp-scroll"></div>';
        const quick = $('.rp-quick', panel), search = $('input', panel);
        const toggle = $('.rp-toggle', panel), grid = $('.rp-scroll', panel);
        const sections = groups.map(([name]) => ({name, buttons:[]}));
        for (const {emoji, title} of items) {
            const key = normalize(emoji);
            const own = normalize(mine) === key;
            const index = groups.findIndex(([, labels]) => labels[key]);
            const section = sections[index < 0 ? sections.length - 1 : index];
            const tags = groups[index]?.[1][key] || '';
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'rp-emoji' + (own ? ' mine' : '');
            button.dataset.emoji = own ? mine : emoji;
            button.textContent = emoji;
            button.setAttribute('aria-pressed', String(own));
            button.setAttribute('aria-label', (own ? 'Снять реакцию ' : '') + (title || emoji));
            section.buttons.push({button, terms:normalize([emoji,title,tags,section.name].join(' '))});
            if (own) quick.prepend(button.cloneNode(true));
            else if (quick.childElementCount < 6) quick.append(button.cloneNode(true));
            if (quick.childElementCount > 6) quick.lastChild.remove();
        }
        function filter() {
            grid.replaceChildren();
            const query = normalize(search.value.trim());
            for (const {name, buttons} of sections) {
                const matches = buttons.filter(b => b.terms.includes(query));
                if (!matches.length) continue;
                const heading = document.createElement('strong');
                heading.textContent = name;
                grid.append(heading, ...matches.map(b => b.button));
            }
            if (!grid.childElementCount) {
                const empty = document.createElement('strong');
                empty.textContent = 'Ничего не найдено';
                grid.append(empty);
            }
            grid.scrollTop = 0;
        }
        search.oninput = filter;
        const viewport = window.visualViewport;
        function fit() {
            pop.style.setProperty('--rp-height', (viewport?.height || innerHeight) + 'px');
            pop.style.setProperty('--rp-top', (viewport?.offsetTop || 0) + 'px');
            menu.scrollTop = 0;
        }
        menu.releaseReactions = () => {
            viewport?.removeEventListener('resize', fit);
            viewport?.removeEventListener('scroll', fit);
        };
        function expand(open) {
            if (open) {
                filter();
                fit();
                viewport?.addEventListener('resize', fit);
                viewport?.addEventListener('scroll', fit);
            } else {
                menu.releaseReactions();
                search.blur();
                search.value = '';
            }
            pop.classList.toggle('rp-open', open);
            grid.inert = !open;
            toggle.setAttribute('aria-expanded', String(open));
            toggle.setAttribute('aria-label', open ? 'Свернуть реакции' : 'Ещё реакции');
        }
        toggle.onclick = () => expand(!pop.classList.contains('rp-open'));
        panel.onkeydown = e => {
            if (e.key === 'Escape' && pop.classList.contains('rp-open')) {
                e.stopPropagation();
                expand(false);
                toggle.focus({preventScroll:true});
            }
        };
    };
})();
