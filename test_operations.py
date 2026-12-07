"""Exercise the administrative workflows against disposable databases."""
import base64
import datetime as dt
from pathlib import Path
from unittest.mock import patch
import unittest

import operations
import production_db
import server
import test_workflow as fixture


class OperationsTests(unittest.TestCase):
    setUp = fixture.WorkflowTests.setUp
    tearDown = fixture.WorkflowTests.tearDown
    client = fixture.WorkflowTests.client
    create = fixture.WorkflowTests.create

    def test_temporary_delegate_reviews_without_receiving_employee_access(self):
        code, user = self.admin('employees',{'company_id':1,'name':'مشرف بديل','login_role':'manager',
                                             'login_password':'SubstituteFixture@2026'})
        self.assertEqual(code,201,user)
        substitute=self.client('مشرف بديل','SubstituteFixture@2026','manager')
        principal=self.manager('me')[1]['employee_id']
        rid=self.create()
        with server.conn() as c:
            c.execute("UPDATE companies SET approval_mode='supervisor_then_admin' WHERE id=1")
        day=server.TODAY().isoformat()
        task=self.manager('work-tasks?employee_id=2',{'action':'assign','day':day,'title':'مراجعة الملفات'})[1][0]
        self.employee('work-tasks',{'action':'submitted','id':task['id']})
        self.assertEqual(substitute(f'requests/{rid}')[0],403)
        code, rows=self.admin('operations/delegates',{'principal_id':principal,'substitute_id':user['id'],
                                                     'starts':day,'ends':day})
        self.assertEqual(code,200,rows)
        self.assertIn(rid,[r['id'] for r in substitute('dashboard')[1]['needs_action']['requests']])
        self.assertEqual(substitute(f'requests/{rid}')[1]['delegated_review'],True)
        self.assertEqual(substitute('attendance?employee_id=2')[0],403)
        self.assertEqual(substitute('work-tasks?employee_id=2',{'action':'assign','day':day,'title':'غير متاح'})[0],403)
        self.assertEqual(substitute('work-tasks?employee_id=2',{'action':'approved','id':task['id']})[0],200)
        self.assertEqual(substitute(f'requests/{rid}',{'status':'approved'})[0],200)
        self.assertEqual(substitute(f'requests/{rid}',{'status':'rejected','note':'اختبار'})[0],403)
        decision=self.admin(f'requests/{rid}')[1]['decisions'][0]
        self.assertEqual((decision['username'],decision['acting_for_employee_id']),('مشرف بديل',principal))
        self.assertEqual(self.admin(f'requests/{rid}',{'status':'approved'})[0],200)
        pending=self.create()
        with patch.object(server,'TODAY',lambda:dt.date.fromisoformat(day)+dt.timedelta(days=1)):
            self.assertEqual(substitute(f'requests/{pending}')[0],403)

    def test_payroll_snapshot_preserves_reviewed_deductions(self):
        path='operations/payroll?company_id=1&month=2026-10'
        with patch.object(server,'TODAY',lambda:dt.date(2026,11,2)):
            code, preview=self.admin(path)
            self.assertEqual(code,200,preview)
            self.assertFalse(preview['closed'])
            self.assertEqual(self.manager(path)[0],403)
            data={'company_id':1,'month':'2026-10','version':preview['version'],
                  'adjustments':{'2':{'advance_deduction':'50','adjustment':'15','note':'قسط سلفة وتعديل معتمد'}}}
            row=next(row for row in preview['rows'] if row['employee_id']==2)
            self.assertEqual(self.admin('operations/payroll',{**data,'version':'stale'})[0],409)
            code, closed=self.admin('operations/payroll',data)
            self.assertEqual(code,200,closed)
            self.assertTrue(closed['closed'])
            result=next(row for row in closed['rows'] if row['employee_id']==2)
            self.assertAlmostEqual(result['net_final'],row['net_estimate']-35,places=2)
            self.assertEqual(self.admin('employees/2',{'basic':7777})[0],200)
            self.assertEqual(self.admin(path)[1]['rows'],closed['rows'])
            self.assertEqual(self.admin('operations/payroll',data)[0],409)

    def test_asset_handoff_and_expiry_notifications(self):
        path='operations/assets'
        code, assets=self.admin(path,{'action':'create','company_id':1,'code':'IT-01','name':'حاسب','category':'جهاز'})
        self.assertEqual(code,200,assets)
        asset=assets[0]['id']
        pdf=b'%PDF-1.4\n%%EOF'
        attach={'name':'handoff.pdf','mime':'application/pdf','data':base64.b64encode(pdf).decode()}
        day=server.TODAY().isoformat()
        assigned={'action':'assign','id':asset,'employee_id':2,'day':day,'attachments':[attach]}
        self.assertEqual(self.admin(path,assigned)[0],200)
        self.assertEqual(self.admin(path,assigned)[0],409)
        self.assertEqual(self.admin(path,{'action':'return','id':asset,'day':day})[0],200)
        history=self.admin(path+'?id='+str(asset))[1]
        self.assertEqual([event['action'] for event in history],['return','assign'])
        download='operations/asset-files/'+str(history[1]['files'][0]['id'])
        self.assertEqual(self.employee(download)[0],403)
        self.assertEqual(self.admin(download,binary=True)[1],pdf)
        self.assertEqual(self.admin('operations/expiries',{'employee_id':2,'expires_on':'2026-11-01'})[0],200)
        for _ in range(2):
            with server.conn() as c:operations.expiry_pass(c,server)
        alerts=[row for row in self.admin('notifications')[1] if row['source_hash']=='#expiry-2' and row['message'].startswith('الإقامة')]
        self.assertEqual(len(alerts),1)

    def test_daily_backup_weekly_restore_and_failure_alert(self):
        root=Path(self.temp.name)
        source=root/'production.sqlite3'
        backup_dir=root/'snapshots'
        identity=production_db.initialize(source,'backup_admin','ProductionFixture@2026','Test owner')['database_id']
        with patch.object(server,'DB',source),patch.object(server,'TODAY',lambda:dt.date(2026,10,26)):
            operations.backup_pass(server,backup_dir,identity)
            operations.backup_pass(server,backup_dir,identity)
            files=list(backup_dir.glob('*.sqlite3'))
            self.assertEqual(len(files),1)
            self.assertEqual(production_db.inspect_database(files[0],identity)['database_id'],identity)
            with patch.object(server,'TODAY',lambda:dt.date(2026,10,27)),patch.object(production_db,'copy_database',side_effect=OSError('test failure')):
                with self.assertLogs(level='ERROR'):
                    operations.backup_pass(server,backup_dir,identity)
                    operations.backup_pass(server,backup_dir,identity)
            with server.conn() as c:
                runs=c.execute("SELECT status FROM operation_events WHERE kind='backup' ORDER BY day").fetchall()
                self.assertEqual([row[0] for row in runs],['verified','failed'])
                self.assertEqual(c.execute("SELECT COUNT(*) FROM notifications WHERE source_hash='#operations-backups'").fetchone()[0],1)
