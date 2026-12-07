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
   'افتح الصفحة بمتصفح سفاري (Safari).',
   'اضغط على «مشاركة»، وبعدها اختر «إضافة إلى الشاشة الرئيسية».',
   'إذا ظهر خيار «فتح كتطبيق ويب»، فعّله واضغط «إضافة».'
  ]
 },
 android: {
  title: 'ثبّت أُسس المسار على الأندرويد',
  steps: [
   'افتح الصفحة بمتصفح كروم (Chrome).',
   'اضغط على النقاط الثلاث في المتصفح.',
   'اختر «تثبيت التطبيق» أو «إضافة إلى الشاشة الرئيسية»، وبعدها أكّد الاختيار.'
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
