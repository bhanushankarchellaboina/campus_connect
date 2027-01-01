const supabaseUrl = (import.meta.env.VITE_SUPABASE_URL || '').replace(/\/+$/, '');
const supabaseKey = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY || '';
const storageKey = 'cc.auth.session';
let session = null;

function save(next) {
  session = next;
  if (next) localStorage.setItem(storageKey, JSON.stringify(next));
  else localStorage.removeItem(storageKey);
  return next;
}

async function authRequest(path, body, accessToken) {
  if (!supabaseUrl || !supabaseKey) throw new Error('Supabase sign-in is not configured. Set VITE_SUPABASE_URL and VITE_SUPABASE_PUBLISHABLE_KEY in Vercel.');
  const response = await fetch(`${supabaseUrl}/auth/v1/${path}`, {
    method: 'POST',
    headers: { apikey: supabaseKey, 'Content-Type': 'application/json', ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}) },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.msg || data.message || data.error_description || data.error || `Authentication failed (${response.status})`);
  return data;
}

function storeAuth(data) {
  if (!data.access_token || !data.refresh_token) return null;
  return save({ access_token: data.access_token, refresh_token: data.refresh_token, expires_at: data.expires_at || Math.floor(Date.now() / 1000) + (data.expires_in || 3600), user: data.user });
}

export async function signIn(email, password) {
  return storeAuth(await authRequest('token?grant_type=password', { email, password }));
}

export async function signUp({ email, password, display_name, student_id, department, account_type }) {
  const accountType = account_type === 'organizer' ? 'organizer' : 'student';
  return storeAuth(await authRequest('signup', { email, password, data: { display_name, student_id, department, account_type: accountType } }));
}

export async function currentSession() {
  if (!session) {
    try { session = JSON.parse(localStorage.getItem(storageKey) || 'null'); } catch { session = null; }
  }
  if (!session) return null;
  if (session.expires_at > Math.floor(Date.now() / 1000) + 60) return session;
  try {
    return storeAuth(await authRequest('token?grant_type=refresh_token', { refresh_token: session.refresh_token }));
  } catch {
    save(null);
    return null;
  }
}

export async function signOut() {
  const active = await currentSession();
  if (active) {
    try { await authRequest('logout', {}, active.access_token); } finally { save(null); }
  } else save(null);
}
