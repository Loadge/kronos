/*
 * The two sign-in pages: /login and /setup (the enrollment on the first visit).
 * Plain JavaScript: these pages load before Alpine and the app, and carry no inline script (CSP).
 * Every request is JSON with fetch; the server sets the cookies.
 */
(() => {
  'use strict';

  async function post(path, body) {
    let res;
    try {
      res = await fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(body),
        credentials: 'same-origin',
      });
    } catch {
      throw new Error("Kronos can't reach the server. Try again in a moment.");
    }
    let data = null;
    try { data = await res.json(); } catch { /* no body */ }
    if (!res.ok) {
      let msg = `${res.status} ${res.statusText}`;
      if (data && data.detail) {
        msg = typeof data.detail === 'string' ? data.detail : data.detail.map(d => d.msg).join('; ');
      }
      throw new Error(msg);
    }
    return data;
  }

  // While a request is out: the fields are locked and the main button shows Pico's spinner (on the
  // button only: a busy <form> would lose its layout).
  function busy(form, on) {
    form.querySelectorAll('button, input').forEach(el => { el.disabled = on; });
    const main = form.querySelector('button[type=submit]');
    if (main) main.setAttribute('aria-busy', on ? 'true' : 'false');
  }

  function fail(form, err) {
    const box = form.querySelector('.auth-error');
    box.textContent = err.message;
    box.classList.remove('shake');
    void box.offsetWidth;  // restart the animation
    box.classList.add('shake');
  }

  const digits = v => String(v || '').replace(/\s+/g, '');

  // Signed in: what the app says once on arrival (failed attempts since the last visit).
  function arrive(out, next) {
    if (out.failures_since_last_sign_in) {
      sessionStorage.setItem('k-login-failures', String(out.failures_since_last_sign_in));
    }
    location.replace(next || '/');
  }

  // ── /login ──────────────────────────────────────────────────────────────────────────────
  const login = document.getElementById('login-form');
  if (login) {
    // a note left by the app for this page (after a restore signed everyone out), shown once
    const note = sessionStorage.getItem('k-login-note');
    if (note) {
      sessionStorage.removeItem('k-login-note');
      const box = document.querySelector('.auth-note');
      box.textContent = note;
      box.hidden = false;
    }
    let factor = 'code';
    const switcher = login.querySelector('[data-switch-factor]');
    switcher.addEventListener('click', () => {
      factor = factor === 'code' ? 'recovery' : 'code';
      login.querySelectorAll('[data-factor]').forEach(el => { el.hidden = el.dataset.factor !== factor; });
      switcher.textContent = factor === 'code' ? 'Use a recovery code instead' : 'Use the authenticator app instead';
      login.querySelector(factor === 'code' ? '[name=code]' : '[name=recovery_code]').focus();
    });
    login.addEventListener('submit', async ev => {
      ev.preventDefault();
      const f = login.elements;
      const body = { username: f.username.value.trim(), password: f.password.value };
      if (factor === 'code') body.code = digits(f.code.value);
      else body.recovery_code = f.recovery_code.value.trim();
      if (!body.username || !body.password || !(body.code || body.recovery_code)) {
        fail(login, new Error('Fill in the three fields.'));
        return;
      }
      busy(login, true);
      try {
        const out = await post('/api/auth/login', body);
        if (out.used_recovery_code) {
          // a one-time warning for the app to show: the codes are running down
          sessionStorage.setItem('k-recovery-left', String(out.recovery_codes_left));
        }
        arrive(out, login.dataset.next);
      } catch (err) {
        busy(login, false);
        f.code.value = '';
        f.recovery_code.value = '';
        fail(login, err);
      }
    });
  }

  // ── /login: a passkey ───────────────────────────────────────────────────────────────────
  const passkeyBox = document.querySelector('.auth-passkey');
  if (login && passkeyBox && window.KronosPasskeys?.supported()) {
    fetch('/api/auth/status', { headers: { Accept: 'application/json' } })
      .then(r => r.json())
      .then(st => { passkeyBox.hidden = !st.passkey_login; })
      .catch(() => {});
    const btn = passkeyBox.querySelector('[data-passkey-login]');
    const errBox = passkeyBox.querySelector('[data-passkey-error]');
    btn.addEventListener('click', async () => {
      errBox.textContent = '';
      btn.disabled = true;
      btn.setAttribute('aria-busy', 'true');
      try {
        const begun = await post('/api/auth/passkey/login/begin', {});
        let credential;
        try {
          credential = await window.KronosPasskeys.get(begun.options);
        } catch (err) {
          throw new Error(window.KronosPasskeys.explain(err));
        }
        const out = await post('/api/auth/passkey/login/complete', { handle: begun.handle, credential });
        arrive(out, login.dataset.next);
      } catch (err) {
        errBox.textContent = err.message;
        btn.disabled = false;
        btn.setAttribute('aria-busy', 'false');
      }
    });
  }

  // ── /setup ──────────────────────────────────────────────────────────────────────────────
  const step1 = document.getElementById('setup-1');
  if (step1) {
    const step2 = document.getElementById('setup-2');
    const step3 = document.getElementById('setup-3');
    let who = null;   // { setup_code, username, password, secret }
    let codes = [];

    const show = n => {
      [step1, step2, step3].forEach((el, i) => { el.hidden = i !== n - 1; });
      document.querySelectorAll('[data-step-mark]').forEach(li => {
        li.classList.toggle('on', Number(li.dataset.stepMark) === n);
        li.classList.toggle('done', Number(li.dataset.stepMark) < n);
      });
    };

    step1.addEventListener('submit', async ev => {
      ev.preventDefault();
      const f = step1.elements;
      if (f.password.value !== f.password2.value) {
        fail(step1, new Error('The two passwords are not the same.'));
        return;
      }
      const body = { setup_code: f.setup_code.value.trim(), username: f.username.value.trim(), password: f.password.value };
      busy(step1, true);
      try {
        const out = await post('/api/auth/setup/begin', body);
        who = { ...body, secret: out.secret };
        step2.querySelector('.auth-qr').src = out.qr;
        step2.querySelector('[data-secret]').textContent = out.secret.replace(/(.{4})/g, '$1 ').trim();
        show(2);
        step2.elements.code.focus();
      } catch (err) {
        fail(step1, err);
      } finally {
        busy(step1, false);
      }
    });

    step2.addEventListener('submit', async ev => {
      ev.preventDefault();
      busy(step2, true);
      try {
        const out = await post('/api/auth/setup/complete', { ...who, code: digits(step2.elements.code.value) });
        who = null;  // the password leaves memory as soon as it is not needed
        codes = out.recovery_codes;
        const list = step3.querySelector('[data-codes]');
        list.replaceChildren(...codes.map(c => Object.assign(document.createElement('li'), { textContent: c })));
        show(3);
      } catch (err) {
        step2.elements.code.value = '';
        fail(step2, err);
      } finally {
        busy(step2, false);
      }
    });

    const text = () => `Kronos recovery codes (${location.host}) — each works once\n\n${codes.join('\n')}\n`;
    step3.querySelector('[data-download-codes]').addEventListener('click', () => {
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([text()], { type: 'text/plain' }));
      a.download = 'kronos-recovery-codes.txt';
      document.body.appendChild(a);
      a.click();
      setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 0);
    });
    const copy = step3.querySelector('[data-copy-codes]');
    if (!navigator.clipboard) copy.hidden = true;  // only on https or localhost
    copy.addEventListener('click', async () => {
      try { await navigator.clipboard.writeText(text()); copy.textContent = 'Copied ✓'; } catch { copy.textContent = 'Copy failed'; }
    });
    const saved = step3.querySelector('[data-saved-codes]');
    const finish = step3.querySelector('[data-finish]');
    saved.addEventListener('change', () => { finish.disabled = !saved.checked; });
    finish.addEventListener('click', () => location.replace('/'));
  }
})();
