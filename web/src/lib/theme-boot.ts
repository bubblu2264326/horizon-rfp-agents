export const THEME_KEY = "mandate-theme";
export const SIDEBAR_KEY = "mandate-sidebar";

/**
 * Runs before first paint (inlined in <head>): applies the saved theme and sidebar state to <html>, so a light theme
 * or a collapsed sidebar never flashes the default on load.
 */
export const themeBootScript = `try{var d=document.documentElement,t=localStorage.getItem("${THEME_KEY}");if(t==="light"||t==="dark")d.dataset.theme=t;if(localStorage.getItem("${SIDEBAR_KEY}")==="collapsed")d.dataset.sidebar="collapsed"}catch(e){}`;
