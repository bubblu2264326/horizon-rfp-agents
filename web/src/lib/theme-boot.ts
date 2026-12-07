export const THEME_KEY = "mandate-theme";

/** Runs before first paint (inlined in <head>), so a saved light theme never flashes dark. */
export const themeBootScript = `try{var t=localStorage.getItem("${THEME_KEY}");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;
