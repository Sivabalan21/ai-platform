/** Keeps the secret of an invite while the browser visits Google. Only this tab can read it. */
const KEY = "invite";

export const rememberInvite = (token: string) => sessionStorage.setItem(KEY, token);
export const rememberedInvite = () => sessionStorage.getItem(KEY);
export const forgetInvite = () => sessionStorage.removeItem(KEY);
