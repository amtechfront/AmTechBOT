// theme-init.js — aplica o tema salvo ANTES do CSS pintar a página.
// Arquivo separado e minúsculo de propósito: precisa rodar bem cedo (por
// isso fica no <head>, antes do <link> do dashboard.css), mas continua sendo
// um arquivo externo normal — nunca inline — pra respeitar a CSP
// (script-src 'self', sem 'unsafe-inline').
(function () {
  try {
    var saved = localStorage.getItem('amtech_theme');
    if (saved === 'matrix') {
      document.documentElement.setAttribute('data-theme', 'matrix');
    }
  } catch (e) {
    // localStorage indisponível (modo privado restrito, etc.) — segue com o tema padrão
  }
})();
