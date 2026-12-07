const loginPassword = document.getElementById('loginPassword');
const toggleLoginPassword = document.getElementById('toggleLoginPassword');

function setLoginPasswordVisible(visible) {
 loginPassword.type = visible ? 'text' : 'password';
 toggleLoginPassword.setAttribute('aria-pressed', String(visible));
 toggleLoginPassword.setAttribute('aria-label', visible ? 'إخفاء كلمة المرور' : 'إظهار كلمة المرور');
}

toggleLoginPassword.onclick = () => setLoginPasswordVisible(loginPassword.type === 'password');
document.getElementById('loginForm').addEventListener('reset', () => setLoginPasswordVisible(false));

const installInstructions = {
 ios: {
  title: 'ثبّت أُسس المسار على الآيفون',
  steps: [
   'افتح هذه الصفحة في Safari.',
   'اضغط مشاركة، ثم اختر إضافة إلى الشاشة الرئيسية.',
   'فعّل «فتح كتطبيق ويب» لو ظهر الخيار، ثم اضغط إضافة.'
  ]
 },
 android: {
  title: 'ثبّت أُسس المسار على الأندرويد',
  steps: [
   'افتح هذه الصفحة في Chrome.',
   'اضغط على قائمة الثلاث نقاط في المتصفح.',
   'اختر تثبيت التطبيق أو إضافة إلى الشاشة الرئيسية، ثم اتبع رسالة التأكيد.'
  ]
 }
};

document.querySelectorAll('[data-install-platform]').forEach(button => {
 button.onclick = () => {
  const {title, steps} = installInstructions[button.dataset.installPlatform];
  openModal(title, `<ol class="install-steps">${steps.map(step=>`<li>${esc(step)}</li>`).join('')}</ol><button id="closeInstall" type="button" class="primary">تمام</button>`);
  document.getElementById('closeInstall').onclick = () => document.getElementById('modal').close();
 };
});
