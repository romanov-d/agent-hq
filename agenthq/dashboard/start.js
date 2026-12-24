"use strict";
/* All page modules have registered their handlers before the first render. */
initializeShell();
load();
setInterval(()=>{if(!loading&&!open&&!mobileMenuOpen&&!document.hidden&&!document.activeElement.matches('input,textarea,select,button,[contenteditable=true]'))load()},20000);
