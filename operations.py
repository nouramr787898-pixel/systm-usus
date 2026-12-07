"""Administrative operations, audit-preserving approvals, and scheduled maintenance."""
from contextlib import closing
import calendar
import datetime as dt
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
from urllib.parse import parse_qs, quote, urlparse

import hr


def migrate(c):
    for statement in (
        """CREATE TABLE IF NOT EXISTS approval_delegates (
        id INTEGER PRIMARY KEY, principal_id INTEGER NOT NULL REFERENCES employees(id),
        substitute_id INTEGER NOT NULL REFERENCES employees(id), company_id INTEGER NOT NULL REFERENCES companies(id),
        starts TEXT NOT NULL, ends TEXT NOT NULL, created_by INTEGER NOT NULL REFERENCES users(id),
        revoked_at TEXT)""",
        """CREATE TABLE IF NOT EXISTS payroll_closures (
        company_id INTEGER REFERENCES companies(id), month TEXT NOT NULL, rows_json TEXT NOT NULL,
        closed_by INTEGER NOT NULL REFERENCES users(id), closed_at TEXT NOT NULL, PRIMARY KEY(company_id,month))""",
        """CREATE TABLE IF NOT EXISTS custody_assets (
        id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
        code TEXT NOT NULL, name TEXT NOT NULL, category TEXT NOT NULL, UNIQUE(company_id,code))""",
        """CREATE TABLE IF NOT EXISTS custody_events (
        id INTEGER PRIMARY KEY, asset_id INTEGER NOT NULL REFERENCES custody_assets(id),
        employee_id INTEGER NOT NULL REFERENCES employees(id), action TEXT NOT NULL,
        day TEXT NOT NULL, note TEXT NOT NULL, actor_id INTEGER NOT NULL REFERENCES users(id))""",
        """CREATE TABLE IF NOT EXISTS custody_files (
        id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES custody_events(id),
        name TEXT NOT NULL, mime TEXT NOT NULL, content BLOB NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS residency_dates (
        employee_id INTEGER PRIMARY KEY REFERENCES employees(id), expires_on TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS operation_events (
        event_key TEXT PRIMARY KEY, kind TEXT NOT NULL, day TEXT NOT NULL, status TEXT NOT NULL)""",
        'CREATE INDEX IF NOT EXISTS approval_delegate_active ON approval_delegates(substitute_id,company_id,starts,ends)',
        'CREATE INDEX IF NOT EXISTS custody_asset_events ON custody_events(asset_id,id)',
    ):
        c.execute(statement)
    for table, column, declaration in (
        ('request_decisions','acting_for_employee_id','INTEGER REFERENCES employees(id)'),
        ('notifications','source_hash','TEXT'),
    ):
        if column not in {row[1] for row in c.execute('PRAGMA table_info('+table+')')}:
            c.execute(f'ALTER TABLE {table} ADD COLUMN {column} {declaration}')


def supervisor_ids(c, user, day):
    if user['role'] != 'manager':
        return set()
    ids = {user['employee_id']}
    rows = c.execute("""SELECT d.principal_id FROM approval_delegates d
        JOIN employees e ON e.id=d.principal_id AND e.company_id=d.company_id AND e.archived=0
        JOIN users principal ON principal.employee_id=e.id AND principal.role='manager' AND principal.company_id=d.company_id
        JOIN employees substitute ON substitute.id=d.substitute_id AND substitute.company_id=d.company_id AND substitute.archived=0
        WHERE d.substitute_id=? AND d.company_id=? AND d.revoked_at IS NULL AND d.starts<=? AND d.ends>=?""",
        (user['employee_id'],user['company_id'],day,day))
    ids.update(row[0] for row in rows)
    return ids


def acts_for(c, user, employee, day):
    return (user['role']=='manager' and employee['id']!=user['employee_id']
            and employee['company_id']==user['company_id']
            and employee['manager_id'] in supervisor_ids(c,user,day))


def expiry_rows(c):
    rows = c.execute("""SELECT e.id,e.name,e.company_id,co.name company_name,e.contract_end,
        r.expires_on residency_end,i.end_date insurance_end FROM employees e
        JOIN companies co ON co.id=e.company_id AND co.archived=0
        LEFT JOIN residency_dates r ON r.employee_id=e.id
        LEFT JOIN employee_insurance i ON i.employee_id=e.id
        WHERE e.archived=0 ORDER BY e.name""").fetchall()
    return [dict(row) for row in rows]


EXPIRY_LABELS = {'contract_end':'العقد','residency_end':'الإقامة','insurance_end':'التأمين'}


def announce(c, core, message, source=None):
    c.execute("""INSERT INTO notifications(user_id,message,created_at,source_hash)
        SELECT id,?,?,? FROM users WHERE role='admin'""",(message,core.now(),source))


def expiry_pass(c, core):
    today = core.TODAY()
    for row in expiry_rows(c):
        for field,label in EXPIRY_LABELS.items():
            if not row[field]:
                continue
            remaining = (dt.date.fromisoformat(row[field])-today).days
            if not 0<=remaining<=30:
                continue
            threshold = 0 if remaining==0 else 7 if remaining<=7 else 30
            key = f'expiry:{row["id"]}:{field}:{row[field]}:{threshold}'
            added = c.execute('INSERT OR IGNORE INTO operation_events VALUES(?,?,?,?)',
                              (key,'expiry',today.isoformat(),'sent')).rowcount
            if added:
                announce(c,core,f'{label} للموظف {row["name"]} ينتهي بتاريخ {row[field]}.',
                         f'#expiry-{row["id"]}')


def backup_pass(core, directory, expected_id):
    import production_db
    day=core.TODAY().isoformat()
    key='backup:'+day
    name=f'usus-{expected_id}-{day}'
    copies=sorted(directory.glob(name+'*.sqlite3'),key=lambda path:('-retry-' in path.name,path.name))
    target=copies[-1] if copies else directory/(name+'.sqlite3')
    with closing(core.conn()) as c:
        row=c.execute('SELECT status FROM operation_events WHERE event_key=?',(key,)).fetchone()
        if row and row['status']=='verified' and target.is_file():
            return
    try:
        if not target.exists():
            try:
                production_db.copy_database(core.DB,target,expected_id)
            except FileExistsError:
                pass  # Another instance completed an atomic copy.
        try:
            production_db.inspect_database(target,expected_id)
        except (OSError,ValueError,sqlite3.Error):
            # Keep the suspect file and validate a fresh snapshot instead.
            timestamp=dt.datetime.now(dt.timezone.utc).strftime('%H%M%S%f')
            target=directory/(name+'-retry-'+timestamp+'.sqlite3')
            production_db.copy_database(core.DB,target,expected_id)
        if core.TODAY().weekday()==0:
            with tempfile.TemporaryDirectory(dir=directory,prefix='.restore-check-') as folder:
                restored=Path(folder)/'restored.sqlite3'
                production_db.copy_database(target,restored,expected_id)
        status='verified'
    except (OSError,ValueError,RuntimeError,sqlite3.Error):
        logging.exception('Scheduled backup check failed')
        status='failed'
    with closing(core.conn()) as c, c:
        c.execute('BEGIN IMMEDIATE')
        prior=c.execute('SELECT status FROM operation_events WHERE event_key=?',(key,)).fetchone()
        if status=='failed' and (not prior or prior['status']!='failed'):
            announce(c,core,'تعذّر التحقق من النسخة الاحتياطية اليومية. راجع سجل النسخ في لوحة التشغيل.','#operations-backups')
        c.execute("""INSERT INTO operation_events VALUES(?,?,?,?) ON CONFLICT(event_key)
            DO UPDATE SET status=excluded.status""",(key,'backup',day,status))


def start(core):
    def run():
        while not stop.is_set():
            try:
                with closing(core.conn()) as c, c:
                    c.execute('BEGIN IMMEDIATE')
                    expiry_pass(c,core)
            except Exception:
                logging.exception('Expiry check failed')
            expected_id=os.environ.get('EHKAM_DB_ID','').strip()
            if re.fullmatch(r'[a-fA-F0-9-]{36}',expected_id) and core.persistent_database_required():
                try:
                    backup_pass(core,core.DB.resolve().parent/'scheduled-backups',expected_id)
                except Exception:
                    logging.exception('Backup scheduler failed')
            stop.wait(300)
    stop=threading.Event()
    threading.Thread(target=run,daemon=True,name='operations-maintenance').start()
    return stop


def positive_id(value, core):
    if not re.fullmatch(r'[1-9]\d{0,17}',str(value)):
        core.fail('اختر سجلًا صالحًا')
    return int(value)


def active_company(c, company, core):
    if not c.execute('SELECT 1 FROM companies WHERE id=? AND archived=0',(company,)).fetchone():
        core.fail('الشركة غير متاحة',404)


def payroll_preview(c, u, company, month, core):
    if not isinstance(month,str) or not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])',month):
        core.fail('اختر شهرًا صالحًا')
    year,number=map(int,month.split('-'))
    if year<1900:
        core.fail('اختر شهرًا صالحًا')
    saved=c.execute('SELECT * FROM payroll_closures WHERE company_id=? AND month=?',(company,month)).fetchone()
    if saved:
        return {'closed':True,'rows':json.loads(saved['rows_json']),'closed_at':saved['closed_at'],'closed_by':saved['closed_by']}
    active_company(c,company,core)
    start=month+'-01'
    end=f'{month}-{calendar.monthrange(year,number)[1]:02d}'
    rows=hr.report_rows(c,u,{'type':['salaries'],'company_id':[str(company)],'from':[start],'to':[end]},core)
    for row in rows:
        row['advances']=[dict(x) for x in c.execute("""SELECT id,amount,installment FROM requests
            WHERE employee_id=? AND company_id=? AND type='advance' AND status='approved'
            AND substr(updated_at,1,10)<=? ORDER BY id""",(row['employee_id'],company,end))]
    token=hashlib.sha256(json.dumps(rows,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return {'closed':False,'rows':rows,'version':token}


def money(value, core, allow_negative=False):
    try:
        value=Decimal(str(value))
        if not value.is_finite() or abs(value)>10000000 or (value<0 and not allow_negative):
            raise InvalidOperation
        return value.quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
    except InvalidOperation:
        core.fail('أدخل مبلغًا صالحًا')


def handle(h,c,u,path,method,core):
    if not path.startswith('/api/operations/'):
        return False
    if u['role']!='admin':
        core.fail('هذه العملية للإدارة فقط',403)
    resource=path.removeprefix('/api/operations/')
    qs=parse_qs(urlparse(h.path).query)
    data=h.input() if method=='POST' else {}
    if method=='POST':
        c.execute('BEGIN IMMEDIATE')
    if resource=='delegates':
        result=delegates(c,u,data,method,core)
    elif resource=='payroll':
        company=positive_id(data.get('company_id') if method=='POST' else qs.get('company_id',[''])[0],core)
        month=data.get('month') if method=='POST' else qs.get('month',[''])[0]
        result=payroll_preview(c,u,company,month,core)
        if method=='POST':
            if result['closed']:
                core.fail('الكشف مقفل بالفعل',409)
            if not result['rows'] or data.get('version')!=result['version']:
                core.fail('تغيّرت بيانات الكشف. حدّث المعاينة قبل الإقفال.',409)
            year,number=map(int,month.split('-'))
            if dt.date(year,number,calendar.monthrange(year,number)[1])>core.TODAY():
                core.fail('يمكن إقفال الكشف بعد اكتمال الشهر فقط')
            adjustments=data.get('adjustments',{})
            if not isinstance(adjustments,dict) or not set(adjustments)<= {str(row['employee_id']) for row in result['rows']}:
                core.fail('التعديلات غير صالحة')
            for row in result['rows']:
                values=adjustments.get(str(row['employee_id']),{})
                if not isinstance(values,dict):
                    core.fail('التعديل غير صالح')
                advances=money(values.get('advance_deduction',0),core)
                adjustment=money(values.get('adjustment',0),core,True)
                note=str(values.get('note','')).strip()
                if len(note)>500 or ((advances or adjustment) and not note):
                    core.fail('أدخل سبب الاستقطاع أو التعديل، بحد أقصى 500 حرف')
                net=(money(row['earned_for_period'],core)-money(row['approved_absence_deductions'],core)
                     -money(row['unpaid_leave_deductions'],core)+adjustment-advances)
                if net<0:
                    core.fail('صافي الراتب بعد التعديل لا يمكن أن يكون سالبًا')
                row.update(advance_deduction=float(advances),adjustment=float(adjustment),
                           adjustment_note=note,net_final=float(net))
            c.execute('INSERT INTO payroll_closures VALUES(?,?,?,?,?)',
                      (company,month,json.dumps(result['rows'],ensure_ascii=False),u['id'],core.now()))
            core.record(c,u,'payroll_close','company',company,month)
            result=payroll_preview(c,u,company,month,core)
    elif resource=='assets':
        result=assets(c,u,data,method,core,qs)
    elif re.fullmatch(r'asset-files/\d+',resource) and method=='GET':
        item=c.execute('SELECT * FROM custody_files WHERE id=?',(int(resource.split('/')[-1]),)).fetchone()
        if not item:
            core.fail('المرفق غير موجود',404)
        h.write(item['content'],ctype=item['mime'],headers={'Content-Disposition':"attachment; filename*=UTF-8''"+quote(item['name'],safe=''),'X-Content-Type-Options':'nosniff'})
        return True
    elif resource=='expiries':
        if method=='POST':
            employee=positive_id(data.get('employee_id'),core)
            core.user_allowed_emp(c,u,employee)
            expiry=core.normalize_date(data.get('expires_on'))
            if expiry:
                c.execute('INSERT INTO residency_dates VALUES(?,?) ON CONFLICT(employee_id) DO UPDATE SET expires_on=excluded.expires_on',(employee,expiry))
            else:
                c.execute('DELETE FROM residency_dates WHERE employee_id=?',(employee,))
            core.record(c,u,'residency_expiry','employee',employee,expiry or '')
        result=expiry_rows(c)
    elif resource=='backups' and method=='GET':
        result={'scheduled':bool(os.environ.get('EHKAM_DB_ID','').strip()),'runs':[dict(row) for row in c.execute(
            "SELECT day,status FROM operation_events WHERE kind='backup' ORDER BY day DESC LIMIT 30")]}
    else:
        core.fail('المسار غير موجود',404)
    c.commit()
    h.write(result)
    return True


def delegates(c,u,data,method,core):
    if method=='POST':
        if data.get('action')=='revoke':
            delegate=positive_id(data.get('id'),core)
            if not c.execute('UPDATE approval_delegates SET revoked_at=? WHERE id=? AND revoked_at IS NULL',
                             (core.now(),delegate)).rowcount:
                core.fail('التفويض غير متاح',404)
        else:
            principal=positive_id(data.get('principal_id'),core)
            substitute=positive_id(data.get('substitute_id'),core)
            starts=core.normalize_date(data.get('starts'));ends=core.normalize_date(data.get('ends'))
            if not starts or not ends or ends<starts or ends<core.TODAY().isoformat() or principal==substitute:
                core.fail('اختر مشرفين مختلفين وفترة تفويض صالحة')
            companies=[row[0] for row in c.execute("""SELECT DISTINCT e.company_id FROM employees e
                JOIN users u ON u.employee_id=e.id AND u.role='manager' AND u.company_id=e.company_id
                JOIN companies co ON co.id=e.company_id
                WHERE e.id IN (?,?) AND e.archived=0 AND co.archived=0
                GROUP BY e.company_id HAVING COUNT(DISTINCT e.id)=2""",(principal,substitute))]
            if not companies:
                core.fail('المشرف والبديل لازم يكونون مشرفين نشطين في نفس الشركة')
            if c.execute("""SELECT 1 FROM approval_delegates WHERE principal_id=? AND revoked_at IS NULL
                AND starts<=? AND ends>=?""",(principal,ends,starts)).fetchone():
                core.fail('يوجد تفويض متداخل للمشرف خلال الفترة المحددة',409)
            delegate=c.execute("""INSERT INTO approval_delegates(principal_id,substitute_id,company_id,starts,ends,created_by)
                VALUES(?,?,?,?,?,?)""",(principal,substitute,companies[0],starts,ends,u['id'])).lastrowid
        core.record(c,u,'approval_delegation','delegation',delegate)
    return [dict(row) for row in c.execute("""SELECT d.*,p.name principal,s.name substitute
        FROM approval_delegates d JOIN employees p ON p.id=d.principal_id
        JOIN employees s ON s.id=d.substitute_id ORDER BY d.id DESC""")]


def assets(c,u,data,method,core,qs):
    if method=='POST':
        action=data.get('action')
        if action=='create':
            company=positive_id(data.get('company_id'),core)
            active_company(c,company,core)
            code,name,category=(str(data.get(key,'')).strip() for key in ('code','name','category'))
            if not code or not name or not category or len(code)>64 or len(name)>160 or len(category)>80:
                core.fail('أكمل رمز العهدة واسمها ونوعها')
            if c.execute('SELECT 1 FROM custody_assets WHERE company_id=? AND code=?',(company,code)).fetchone():
                core.fail('رمز العهدة مستخدم في الشركة',409)
            asset=c.execute('INSERT INTO custody_assets(company_id,code,name,category) VALUES(?,?,?,?)',
                            (company,code,name,category)).lastrowid
        elif action in ('assign','return'):
            asset=positive_id(data.get('id'),core)
            row=c.execute('SELECT * FROM custody_assets WHERE id=?',(asset,)).fetchone()
            if not row:
                core.fail('العهدة غير موجودة',404)
            latest=c.execute('SELECT * FROM custody_events WHERE asset_id=? ORDER BY id DESC LIMIT 1',(asset,)).fetchone()
            assigned=latest and latest['action']=='assign'
            if action=='assign':
                if assigned:
                    core.fail('العهدة مسلّمة حاليًا',409)
                employee=core.user_allowed_emp(c,u,positive_id(data.get('employee_id'),core))
                if employee['archived'] or employee['company_id']!=row['company_id']:
                    core.fail('اختر موظفًا نشطًا من نفس الشركة')
                employee_id=employee['id']
            else:
                if not assigned:
                    core.fail('العهدة غير مسلّمة حاليًا',409)
                employee_id=latest['employee_id']
            day=core.normalize_date(data.get('day'))
            note=str(data.get('note','')).strip()
            if not day or day>core.TODAY().isoformat() or (latest and day<latest['day']) or len(note)>500:
                core.fail('راجع التاريخ والملاحظات')
            event=c.execute("""INSERT INTO custody_events(asset_id,employee_id,action,day,note,actor_id)
                VALUES(?,?,?,?,?,?)""",(asset,employee_id,action,day,note,u['id'])).lastrowid
            for name,mime,content in core.validate_attachments(data.get('attachments',[])):
                c.execute('INSERT INTO custody_files(event_id,name,mime,content) VALUES(?,?,?,?)',(event,name,mime,content))
        else:
            core.fail('إجراء العهدة غير صالح')
        core.record(c,u,'custody_'+action,'asset',asset)
    if method=='GET' and qs.get('id'):
        asset=positive_id(qs['id'][0],core)
        rows=[dict(row) for row in c.execute("""SELECT e.*,p.name employee_name,u.username actor
            FROM custody_events e JOIN employees p ON p.id=e.employee_id JOIN users u ON u.id=e.actor_id
            WHERE e.asset_id=? ORDER BY e.id DESC""",(asset,))]
        for row in rows:
            row['files']=[dict(file) for file in c.execute('SELECT id,name FROM custody_files WHERE event_id=? ORDER BY id',(row['id'],))]
        return rows
    return [dict(row) for row in c.execute("""SELECT a.*,co.name company_name,last.action,last.employee_id,last.day,
        e.name employee_name FROM custody_assets a JOIN companies co ON co.id=a.company_id
        LEFT JOIN custody_events last ON last.id=(SELECT MAX(id) FROM custody_events WHERE asset_id=a.id)
        LEFT JOIN employees e ON e.id=last.employee_id ORDER BY a.id DESC""")]
