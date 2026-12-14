const access = document.getElementById('customer-access');
if (access && /^[A-Za-z0-9_-]{43}$/.test(location.hash.slice(1))) {
  document.getElementById('customer-token').value = location.hash.slice(1);
  history.replaceState(null, '', location.pathname);
  access.requestSubmit();
}
const attachment = document.getElementById('document');
if (attachment) {
  const filename = document.getElementById('document-name');
  const picker = attachment.parentElement;
  picker.classList.add('customer-upload-active');
  picker.querySelector('.customer-file-button').hidden = false;
  filename.hidden = false;
  attachment.addEventListener('change', () => {
    filename.textContent = attachment.files[0]?.name ?? 'فایلی انتخاب نشده';
  });
}
