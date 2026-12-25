(() => {
  'use strict';
  const screen = document.getElementById('auth-screen');
  const shell = document.querySelector('.site-shell');
  const form = document.getElementById('auth-form');
  const loginTab = document.getElementById('auth-login-tab');
  const registerTab = document.getElementById('auth-register-tab');
  const nameField = document.getElementById('auth-name-field');
  const nameInput = document.getElementById('auth-name');
  const emailInput = document.getElementById('auth-email');
  const passwordInput = document.getElementById('auth-password');
  const error = document.getElementById('auth-error');
  const submit = document.getElementById('auth-submit');
  let mode = 'login';
  let readyResolve;
  const ready = new Promise(resolve => { readyResolve = resolve; });
  window.ZhizhiAuth = { ready };

  function setMode(next) {
    mode = next;
    const registering = mode === 'register';
    loginTab.classList.toggle('active', !registering);
    registerTab.classList.toggle('active', registering);
    loginTab.setAttribute('aria-selected', String(!registering));
    registerTab.setAttribute('aria-selected', String(registering));
    nameField.hidden = !registering;
    nameInput.required = registering;
    emailInput.type = registering ? 'email' : 'text';
    emailInput.autocomplete = registering ? 'email' : 'username';
    emailInput.closest('label').firstChild.textContent = registering ? '邮箱' : '账号或邮箱';
    passwordInput.autocomplete = registering ? 'new-password' : 'current-password';
    passwordInput.minLength = registering ? 12 : 1;
    document.getElementById('auth-password-hint').hidden = !registering;
    document.getElementById('auth-title').textContent = registering ? '创建研究账号' : '欢迎回来';
    document.getElementById('auth-subtitle').textContent = registering ? '建立属于你的论文研究空间' : '进入你的论文研究工作台';
    submit.textContent = registering ? '注册并进入' : '登录';
    error.hidden = true;
  }

  function showApp(user) {
    screen.hidden = true;
    shell.hidden = false;
    document.getElementById('account-logout').title = `${user.name} · 退出登录`;
    document.getElementById('account-role').hidden = user.role !== 'admin';
    readyResolve(user);
  }

  async function checkSession() {
    if (location.protocol === 'file:') {
      screen.hidden = false;
      error.textContent = '请通过本机服务地址 http://127.0.0.1:8502 打开知之。';
      error.hidden = false;
      submit.disabled = true;
      return;
    }
    try {
      const response = await fetch('/api/auth/me', { credentials: 'same-origin', cache: 'no-store' });
      if (response.ok) {
        const data = await response.json();
        showApp(data.user);
      } else {
        screen.hidden = false;
        if (response.status === 404) {
          error.textContent = '当前服务端版本过旧，请重启 serve_zhizhi.py 后刷新页面。';
          error.hidden = false;
        }
      }
    } catch (_) {
      screen.hidden = false;
      error.textContent = '无法连接本机服务，请检查服务是否已启动。';
      error.hidden = false;
    }
  }

  loginTab.addEventListener('click', () => setMode('login'));
  registerTab.addEventListener('click', () => setMode('register'));
  form.addEventListener('submit', async event => {
    event.preventDefault();
    error.hidden = true;
    submit.disabled = true;
    const payload = { email: emailInput.value.trim(), password: passwordInput.value };
    if (mode === 'register') payload.name = nameInput.value.trim();
    try {
      const response = await fetch(`/api/auth/${mode}`, {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload)
      });
      const data = await response.json().catch(() => ({}));
      if (response.status === 404) {
        throw new Error('当前服务端版本过旧，请重启 serve_zhizhi.py 后刷新页面。');
      }
      if (!response.ok) throw new Error(data.error || '操作失败，请重试。');
      passwordInput.value = '';
      showApp(data.user);
    } catch (cause) {
      error.textContent = cause.message;
      error.hidden = false;
    } finally {
      submit.disabled = false;
    }
  });
  document.getElementById('account-logout').addEventListener('click', async () => {
    try { await fetch('/api/auth/logout', { method: 'POST', credentials: 'same-origin' }); }
    finally { location.reload(); }
  });
  setMode('login');
  checkSession();
})();
