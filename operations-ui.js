names.operations=['التشغيل الإداري','Administrative operations'];

const operationsTabs={
 delegates:'تفويض الموافقات', payroll:'إقفال الرواتب', assets:'سجل العهد',
 expiries:'تنبيهات الانتهاء', backups:'النسخ الاحتياطية',
};
let selectedOperation='delegates';
let selectedExpiry=null;
let payrollSelection={company_id:'', month:''};

function operationsForm(title,fields,save,label='حفظ'){
 openModal(title,formwrap(fields,label),save);
}

async function operationsPage(){
 if(me.role!=='admin')return;
 const operation=selectedOperation;
 const active=activeCompanyOptions();
 const root=$('#main');
 root.innerHTML=`<div class="page-intro"><h3>التشغيل الإداري</h3></div>
  <div class="actions operations-tabs">${Object.entries(operationsTabs).map(([id,title])=>
   `<button type="button" data-operation="${id}" class="${id===operation?'primary':'ghost'}"
     aria-pressed="${id===operation}">${title}</button>`).join('')}</div>
  <section class="panel" id="operationBody"><p role="status">جارٍ تحميل السجلات…</p></section>`;
 root.querySelectorAll('[data-operation]').forEach(button=>button.onclick=()=>{
  selectedOperation=button.dataset.operation;selectedExpiry=null;render();
 });
 const body=$('#operationBody');
 const url='/operations/'+operation;
 const stillOpen=()=>body.isConnected&&view==='operations'&&operation===selectedOperation;
 const date=currentDate();
 if(operation==='payroll'){
  if(!active.length){body.textContent='أضف شركة أولًا.';return}
  payrollSelection.company_id=active.some(([id])=>String(id)===String(payrollSelection.company_id))
   ?payrollSelection.company_id:active[0][0];
  payrollSelection.month ||= date.slice(0,7);
  body.innerHTML=`<h3>مراجعة وإقفال الرواتب</h3>
   <form id="payrollFilter" class="actions">
    ${dropdown('company_id','الشركة',active,payrollSelection.company_id)}
    ${field('month','الشهر','month',payrollSelection.month,'required')}
    <button type="submit" class="primary">عرض الكشف</button>
   </form><div id="payrollResult"></div>`;
  const filter=$('#payrollFilter');
  async function preview(){
   payrollSelection=formValues(filter);
   const selection={...payrollSelection};
   const result=$('#payrollResult');
   result.textContent='جارٍ تحميل الكشف…';
   const details=await api(url+'?'+new URLSearchParams(selection));
   if(!stillOpen()||payrollSelection.company_id!==selection.company_id||payrollSelection.month!==selection.month)return;
   const rows=details.rows;
   result.innerHTML=`<p class="info">${details.closed
    ?'هذا الكشف مقفل، والأرقام المعروضة هي النسخة المعتمدة.'
    :'راجع الخصومات والسلف. سجّل القسط اللي تقرر خصمه والتعديلات وسببها قبل الإقفال.'}</p>
    ${rows.length?`<form id="payrollClose"><div class="table-wrap"><table>
    <thead><tr><th>الموظف</th><th>استحقاق الفترة</th><th>خصم الغياب</th><th>خصم الإجازة غير المدفوعة</th>
    <th>السلف المعتمدة</th><th>قسط السلفة</th><th>تعديل (+ أو −)</th><th>سبب التعديل</th><th>الصافي</th></tr></thead>
    <tbody>${rows.map(row=>{
     const id=row.employee_id;
     const advances=row.advances.map(item=>`EH-${String(item.id).padStart(6,'0')} · ${fmt(item.amount)} / ${fmt(item.installment)}`).join('، ');
     return `<tr data-payroll-employee="${id}"><td data-i18n-ignore>${esc(row.name)}</td><td>${fmt(row.earned_for_period)}</td>
      <td>${fmt(row.approved_absence_deductions)}</td><td>${fmt(row.unpaid_leave_deductions)}</td><td>${esc(advances||'—')}</td>
      <td>${details.closed?fmt(row.advance_deduction):`<input name="advance_deduction" type="number" step=".01" min="0" value="0" aria-label="قسط السلفة">`}</td>
      <td>${details.closed?fmt(row.adjustment):`<input name="adjustment" type="number" step=".01" value="0" aria-label="تعديل الراتب">`}</td>
      <td data-i18n-ignore>${details.closed?esc(row.adjustment_note):`<input name="note" maxlength="500" aria-label="سبب التعديل">`}</td>
      <td data-payroll-net data-base="${row.earned_for_period-row.approved_absence_deductions-row.unpaid_leave_deductions}">${fmt(details.closed?row.net_final:row.net_estimate)}</td></tr>`;
    }).join('')}</tbody></table></div>
    ${details.closed?'':`<button type="submit" class="primary">إقفال الكشف</button>`}</form>`:'<p>ما فيه صفوف رواتب في الكشف.</p>'}`;
   const close=$('#payrollClose');
   if(close&&!details.closed){
    close.oninput=()=>{
     for(const row of close.querySelectorAll('[data-payroll-employee]')){
      const net=row.querySelector('[data-payroll-net]');
      net.textContent=fmt(Number(net.dataset.base)+Number(row.querySelector('[name=adjustment]').value)-Number(row.querySelector('[name=advance_deduction]').value));
     }
    };
    close.onsubmit=async event=>{
     event.preventDefault();
     if(!confirm(tr('تأكيد إقفال الكشف وحفظ الأرقام نهائيًا؟')))return;
     const adjustments={};
     for(const row of close.querySelectorAll('[data-payroll-employee]')){
      adjustments[row.dataset.payrollEmployee]=Object.fromEntries([...row.querySelectorAll('input')].map(input=>[input.name,input.value]));
     }
     const submit=close.querySelector('button');
     submit.disabled=true;
     try{await api(url,{...selection,version:details.version,adjustments});await preview();translatePage()}
     catch(error){notify(error.message,true);submit.disabled=false}
    };
   }
   translatePage();
  }
  filter.onsubmit=event=>{event.preventDefault();preview().catch(error=>notify(error.message,true))};
  await preview();
  return;
 }

 const rows=await api(url);
 if(!stillOpen())return;
 if(operation==='delegates'){
  body.innerHTML=`<div class="page-intro"><h3>تفويض الموافقات</h3><button id="newApprovalDelegate" class="primary">تفويض جديد</button></div>
   <div class="table-wrap"><table><thead><tr><th>المشرف</th><th>البديل</th><th>من</th><th>إلى</th><th>الحالة</th></tr></thead><tbody>
   ${rows.map(row=>`<tr><td data-i18n-ignore>${esc(row.principal)}</td><td data-i18n-ignore>${esc(row.substitute)}</td>
    <td>${dateDisplay(row.starts)}</td><td>${dateDisplay(row.ends)}</td>
    <td>${row.revoked_at?'ملغي':row.ends<date?'منتهي':`<button data-revoke="${row.id}" class="ghost small">إلغاء التفويض</button>`}</td></tr>`).join('')}
   </tbody></table></div>${rows.length?'':'<p>ما فيه تفويضات مسجلة.</p>'}`;
  $('#newApprovalDelegate').onclick=async()=>{
   try{
    const supervisors=await api('/supervisors');
    if(supervisors.length<2)return notify('يلزم وجود مشرفين في نفس الشركة للتفويض.',true);
    const items=supervisors.map(person=>[person.id,`${person.name} · ${active.find(([id])=>id===person.company_id)?.[1]||''}`]);
    operationsForm('تفويض جديد',[dropdown('principal_id','المشرف',items),
     dropdown('substitute_id','المشرف البديل',items,items[1][0]),field('starts','من تاريخ','date',date,'required'),
     field('ends','إلى تاريخ','date','','required')],values=>api(url,values));
   }catch(error){notify(error.message,true)}
  };
  body.querySelectorAll('[data-revoke]').forEach(button=>button.onclick=async()=>{
   if(!confirm(tr('هل تريد إلغاء هذا التفويض؟')))return;
   try{await api(url,{action:'revoke',id:Number(button.dataset.revoke)});await render()}
   catch(error){notify(error.message,true)}
  });
 }else if(operation==='assets'){
  body.innerHTML=`<div class="page-intro"><h3>سجل العهد</h3><button id="newAsset" class="primary">إضافة عهدة</button></div>
   <div class="table-wrap"><table><thead><tr><th>الرمز</th><th>العهدة</th><th>النوع</th><th>الشركة</th><th>المستلم</th><th>الإجراء</th></tr></thead><tbody>
   ${rows.map(row=>`<tr><td data-i18n-ignore>${esc(row.code)}</td><td data-i18n-ignore>${esc(row.name)}</td><td data-i18n-ignore>${esc(row.category)}</td>
    <td data-i18n-ignore>${esc(row.company_name)}</td><td data-i18n-ignore>${esc(row.action==='assign'?row.employee_name:'—')}</td>
    <td><button data-custody="${row.id}" class="secondary small">${row.action==='assign'?'استرجاع':'تسليم'}</button>
    <button data-custody-history="${row.id}" class="ghost small">السجل</button></td></tr>`).join('')}
   </tbody></table></div>${rows.length?'':'<p>ما فيه عهد مسجلة.</p>'}`;
  $('#newAsset').onclick=()=>{
   if(!active.length)return notify('أضف شركة أولًا.',true);
   operationsForm('إضافة عهدة',[dropdown('company_id','الشركة',active),field('code','رمز العهدة','text','','required maxlength="64"'),
    field('name','اسم العهدة','text','','required maxlength="160"'),field('category','نوع العهدة','text','','required maxlength="80"')],
    values=>api(url,{action:'create',...values}));
  };
  body.querySelectorAll('[data-custody]').forEach(button=>button.onclick=()=>{
   const row=rows.find(record=>record.id===Number(button.dataset.custody));
   const returning=row.action==='assign';
   const people=employees.filter(person=>person.company_id===row.company_id&&!person.archived);
   if(!returning&&!people.length)return notify('ما فيه موظفون نشطون في هذه الشركة.',true);
   operationsForm(returning?'استرجاع عهدة':'تسليم عهدة',[
    ...(returning?[]:[dropdown('employee_id','الموظف',people.map(person=>[person.id,person.name]))]),
    field('day','التاريخ','date',date,'required'),field('note','ملاحظات','text','','maxlength="500"'),
    '<label>المرفقات<input name="attachments" type="file" multiple accept=".pdf,.png,.jpg,.jpeg"></label>'
   ],async values=>api(url,{...values,action:returning?'return':'assign',id:row.id,attachments:await requestAttachments($('#modalBody'))}));
  });
  body.querySelectorAll('[data-custody-history]').forEach(button=>button.onclick=async()=>{
   try{
    const history=await api(url+'?id='+Number(button.dataset.custodyHistory));
    openModal('سجل تسليم العهدة',history.map(row=>`<article class="panel">
     <h4>${row.action==='assign'?'تسليم':'استرجاع'} · ${dateDisplay(row.day)}</h4>
     <p data-i18n-ignore>${esc(row.employee_name)} · ${esc(row.actor)}</p><p data-i18n-ignore>${esc(row.note)}</p>
     ${row.files.map(file=>`<p><a data-i18n-ignore href="/api/operations/asset-files/${file.id}" download>${esc(file.name)}</a></p>`).join('')}</article>`).join('')||'<p>ما فيه عمليات مسجلة.</p>');
    translatePage();
   }catch(error){notify(error.message,true)}
  });
 }else if(operation==='expiries'){
  body.innerHTML=`<h3>تواريخ انتهاء العقود والإقامات والتأمين</h3><div class="table-wrap"><table>
   <thead><tr><th>الموظف</th><th>الشركة</th><th>العقد</th><th>الإقامة</th><th>التأمين</th><th>الإجراء</th></tr></thead><tbody>
   ${rows.map(row=>`<tr id="expiry-${row.id}" tabindex="-1">
    <td data-i18n-ignore>${esc(row.name)}</td><td data-i18n-ignore>${esc(row.company_name)}</td>
    ${['contract_end','residency_end','insurance_end'].map(field=>`<td>${esc(dateDisplay(row[field])||'—')}</td>`).join('')}
    <td><button class="ghost small" data-residency="${row.id}">تاريخ الإقامة</button>
    <button class="ghost small" data-expiry-employee="${row.id}">عرض الموظف</button></td></tr>`).join('')}
   </tbody></table></div>`;
  if(selectedExpiry){
   const record=body.querySelector('#expiry-'+selectedExpiry);
   record?.focus();record?.scrollIntoView({block:'center'});
  }
  body.querySelectorAll('[data-residency]').forEach(button=>button.onclick=()=>{
   const row=rows.find(record=>record.id===Number(button.dataset.residency));
   operationsForm('تاريخ انتهاء الإقامة',[field('expires_on','تاريخ انتهاء الإقامة','date',row.residency_end||'','',false)],
    values=>api(url,{...values,employee_id:row.id}));
  });
  body.querySelectorAll('[data-expiry-employee]').forEach(button=>button.onclick=()=>employeeDetail(Number(button.dataset.expiryEmployee)));
 }else{
  body.innerHTML=`<h3>حالة النسخ الاحتياطية</h3><p class="info">${rows.scheduled
   ?'الجدولة مفعّلة: نسخة يومية على وحدة التخزين وفحص استعادة أسبوعي.'
   :'الجدولة تحتاج قاعدة إنتاج مرتبطة بهوية قاعدة بيانات.'}</p>
   ${rows.runs.map(run=>`<p>${esc(dateDisplay(run.day))} · ${run.status==='verified'?'تم التحقق':'تعذّر التحقق'}</p>`).join('')||'<p>ما فيه تشغيل مسجّل حتى الآن.</p>'}`;
 }
 translatePage();
}
