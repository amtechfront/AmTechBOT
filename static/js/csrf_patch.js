/**
 * csrf_patch.js — AmtechBot
 * Intercepta todo fetch() global e injeta X-CSRFToken automaticamente.
 * Deve ser carregado ANTES de qualquer outro script que use fetch().
 */
(function () {
    'use strict';
    const _origFetch = window.fetch;
    window.fetch = function (url, opts) {
        opts = opts || {};

        // Normaliza headers para objeto simples
        if (!opts.headers) {
            opts.headers = {};
        } else if (opts.headers instanceof Headers) {
            // Converte Headers para objeto simples para poder adicionar o token
            const plain = {};
            opts.headers.forEach(function (v, k) { plain[k] = v; });
            opts.headers = plain;
        }

        // Injeta CSRF apenas em requests que modificam estado (não GET/HEAD)
        const method = (opts.method || 'GET').toUpperCase();
        if (method !== 'GET' && method !== 'HEAD') {
            const csrfEl = document.getElementById('csrf_token');
            if (csrfEl && csrfEl.value && !opts.headers['X-CSRFToken']) {
                opts.headers['X-CSRFToken'] = csrfEl.value;
            }
        }

        return _origFetch.call(this, url, opts);
    };
})();
