(function () {
  'use strict';
  const {getJson, requestJson, escapeHtml: e} = window.SlopeKGApi;
  const icons = {
    edit: '<path d="m15 5 4 4M4 20l4-1L20 7a2.8 2.8 0 0 0-4-4L4 15z"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    close: '<path d="m6 6 12 12M6 18 18 6"/>',
    save: '<path d="M5 3h12l4 4v14H3V3zM7 3v6h10V3M7 21v-8h10v8"/>',
  };
  function icon(name) {
    return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name] || icons.edit}</svg>`;
  }
  function status(node, message, state = '') {
    node.textContent = message; node.dataset.state = state;
    node.setAttribute('role', state === 'error' ? 'alert' : 'status');
  }
  async function busy(form, node, action) {
    if (form.dataset.busy === 'true') return;
    form.dataset.busy = 'true'; form.setAttribute('aria-busy', 'true');
    const controls = [...form.querySelectorAll('button,input,select,textarea')].map(el => [el, el.disabled]);
    controls.forEach(([el]) => { el.disabled = true; });
    try { await action(); }
    catch (error) { status(node, error.message, 'error'); }
    finally {
      form.dataset.busy = 'false'; form.removeAttribute('aria-busy');
      controls.forEach(([el, disabled]) => { el.disabled = disabled; });
    }
  }
  async function changed(callback, result, node, message) {
    status(node, message, 'success');
    try { await callback(result); return true; }
    catch (error) { status(node, `${message}，但结果刷新失败：${error.message}。请刷新页面查看。`, 'error'); return false; }
  }

  function mountSlopeEditor(target, row) {
    const toggle=target.querySelector('.manual-edit-toggle'),editor=target.querySelector('.manual-editor');
    const href='./slope-library.html?slope_id='+encodeURIComponent(row.slope_id)+'#attributes';
    const link=document.createElement('a');link.className=toggle.className;link.href=href;
    link.innerHTML=icon('edit')+'<span>录入 / 核对属性</span>';toggle.replaceWith(link);
    editor.hidden=true;
    editor.textContent='属性录入已统一到资料库。旧人工记录保留读取，新的修订分别保存来源、版本和核对意见。';
  }

  async function mountRuleForm(onChanged) {
    const form = document.getElementById('manualRuleForm');
    const toggle = document.getElementById('toggleRuleForm');
    const container = document.getElementById('manualRuleConditions');
    const message = document.getElementById('manualRuleStatus');
    let savedRuleId = null;
    toggle.disabled = true;
    let schema;
    try { schema = await getJson('/api/manual/schema'); }
    catch (error) { status(message, `录入配置读取失败：${error.message}，请刷新重试`, 'error'); return; }
    toggle.disabled = false;
    function setOpen(open) {
      form.hidden = !open; toggle.setAttribute('aria-expanded', String(open));
      toggle.innerHTML = `${icon(open ? 'close' : 'plus')}<span>${open ? '收起表单' : '新建规则'}</span>`;
      if (open) form.elements.namedItem('title').focus();
    }
    toggle.addEventListener('click', () => setOpen(form.hidden));
    document.getElementById('cancelRuleForm').addEventListener('click', () => { setOpen(false); toggle.focus(); });
    function updateRemoveButtons() {
      container.querySelectorAll('.remove-condition').forEach(button => { button.disabled = container.children.length === 1; });
      document.getElementById('addRuleCondition').disabled = container.children.length >= 10;
    }
    function addCondition() {
      if (container.children.length >= 10) return;
      const row = document.createElement('div'); row.className = 'manual-condition-row';
      row.innerHTML = `<label>字段<select class="condition-field">${schema.rule_fields.map(item => `<option value="${e(item.code)}">${e(item.label)}</option>`).join('')}</select></label><label>判断<select class="condition-operator">${schema.rule_operators.map(item => `<option value="${e(item.code)}">${e(item.label)}</option>`).join('')}</select></label><label>比较值<input class="condition-value" placeholder="阈值或文字，多值用逗号分隔"/></label><button class="button ghost small remove-condition" type="button" aria-label="移除此条件">${icon('close')}移除</button>`;
      const operator = row.querySelector('.condition-operator'), value = row.querySelector('.condition-value');
      operator.addEventListener('change', () => {
        value.disabled = operator.value === 'exists';
        value.placeholder = value.disabled ? '无需填写比较值' : '阈值或文字，多值用逗号分隔';
      });
      row.querySelector('.remove-condition').addEventListener('click', () => {
        if (container.children.length > 1) { row.remove(); updateRemoveButtons(); }
      });
      container.appendChild(row); updateRemoveButtons();
    }
    addCondition(); document.getElementById('addRuleCondition').addEventListener('click', addCondition);
    form.addEventListener('submit', event => {
      event.preventDefault();
      const data = new FormData(form);
      const conditions = [...container.children].map(row => ({field:row.querySelector('.condition-field').value,
        operator:row.querySelector('.condition-operator').value, value:row.querySelector('.condition-value').value}));
      const body = Object.fromEntries(['title','match','priority','approval_status','reason','logic_note'].map(key => [key,data.get(key)]));
      body.conditions = conditions;
      if (savedRuleId) body.id = savedRuleId;
      busy(form, message, async () => {
        status(message, '正在校验并保存…');
        const result = await requestJson('/api/manual/rules', {method:'POST', body});
        savedRuleId = result.rule?.id;
        if (await changed(onChanged, result, message, result.message || '规则已保存')) {
          savedRuleId = null; form.reset(); container.replaceChildren(); addCondition(); setOpen(false);
        }
      });
    });
  }

  window.SlopeKGManual = {icon, mountSlopeEditor, mountRuleForm};
})();
