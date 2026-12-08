/*
 * Passkeys in the browser: the bridge between the server's JSON (base64url strings) and the
 * WebAuthn API (ArrayBuffers). Used by the sign-in page (auth.js) and Settings (app.js).
 * Written out by hand rather than PublicKeyCredential.parse*FromJSON / toJSON, which older
 * browsers still lack.
 */
(() => {
  'use strict';

  const enc = buf => btoa(String.fromCharCode(...new Uint8Array(buf)))
    .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const dec = str => {
    const b64 = str.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((str.length + 3) % 4);
    return Uint8Array.from(atob(b64), c => c.charCodeAt(0)).buffer;
  };
  const ids = list => (list || []).map(c => ({ ...c, id: dec(c.id) }));

  function creationOptions(json) {
    const o = structuredClone(json.publicKey);
    o.challenge = dec(o.challenge);
    o.user = { ...o.user, id: dec(o.user.id) };
    o.excludeCredentials = ids(o.excludeCredentials);
    return o;
  }

  function requestOptions(json) {
    const o = structuredClone(json.publicKey);
    o.challenge = dec(o.challenge);
    o.allowCredentials = ids(o.allowCredentials);
    return o;
  }

  // A PublicKeyCredential as the JSON the server (python-fido2) reads.
  function toJSON(cred) {
    const r = cred.response;
    const out = {
      id: cred.id,
      rawId: enc(cred.rawId),
      type: cred.type,
      response: { clientDataJSON: enc(r.clientDataJSON) },
      clientExtensionResults: cred.getClientExtensionResults ? cred.getClientExtensionResults() : {},
    };
    if (cred.authenticatorAttachment) out.authenticatorAttachment = cred.authenticatorAttachment;
    if (r.attestationObject) {
      out.response.attestationObject = enc(r.attestationObject);
      if (r.getTransports) out.response.transports = r.getTransports();
    } else {
      out.response.authenticatorData = enc(r.authenticatorData);
      out.response.signature = enc(r.signature);
      out.response.userHandle = r.userHandle ? enc(r.userHandle) : null;
    }
    return out;
  }

  // What the browser said, in words a person can act on.
  function explain(err) {
    if (!err) return 'The passkey did not answer.';
    if (err.name === 'NotAllowedError') return 'Cancelled, or the key did not answer in time. Try again.';
    if (err.name === 'InvalidStateError') return 'That key is already added.';
    if (err.name === 'SecurityError') return 'This address cannot use passkeys: open Kronos by its name, over HTTPS (or localhost).';
    if (err.name === 'NotSupportedError') return 'This browser or key cannot make this kind of passkey.';
    return err.message || String(err);
  }

  window.KronosPasskeys = {
    // WebAuthn needs a secure context: HTTPS, or localhost
    supported: () => !!(window.PublicKeyCredential && window.isSecureContext && navigator.credentials),
    async create(json) {
      return toJSON(await navigator.credentials.create({ publicKey: creationOptions(json) }));
    },
    async get(json) {
      return toJSON(await navigator.credentials.get({ publicKey: requestOptions(json) }));
    },
    explain,
  };
})();
