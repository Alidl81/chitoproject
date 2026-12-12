const form = document.querySelector('#provision-form');
const status = document.querySelector('#status');
const tg = window.Telegram?.WebApp;

if (tg?.ready) tg.ready();

form.addEventListener('submit', (event) => {
  event.preventDefault();
  const keyId = document.querySelector('#key-id').value.trim();
  const keyInput = document.querySelector('#key-hex');
  const keyHex = keyInput.value.trim();
  keyInput.value = '';
  status.textContent = 'Submitting…';

  if (!tg?.Serverless?.call) {
    status.textContent = 'Open this page inside the dedicated development bot.';
    return;
  }

  tg.Serverless.call('provisionKey', { keyId, keyHex }, (error, result) => {
    if (error || result?.ok !== true) {
      status.textContent = 'Provisioning was rejected. Check the owner ID and one-time state.';
      return;
    }
    status.textContent = `Provisioned key ID ${result.keyId}. The key was not returned.`;
    form.reset();
  });
});
