import unittest
from unittest.mock import Mock, patch
from contextlib import redirect_stdout
from io import StringIO
from datetime import datetime
import sync
from tools import health


class TestSync(unittest.TestCase):
    def setUp(self):
        self.day='2025-05-18'
        self.watch=dict(startTimeLocal=self.day+' 17:45:00',activityId=1,
                        activityType=dict(typeKey='strength_training'))
        self.move=dict(name='哑铃卧推',singleSide=True,sets=[
            dict(done=True,weight='12',reps='10',unit='kg'),
            dict(done=False,weight='50',reps='5',unit='kg')])
        start=datetime.fromisoformat(self.day+'T17:40:00+08:00')
        self.train=dict(start=int(start.timestamp()*1000),movements=[self.move])
        self.client=Mock()
        self.client.get_activities_by_date.return_value=[self.watch]
        self.original=dict(exerciseSets=[dict(setType='ACTIVE',exercises=[dict(category='UNKNOWN')])])
        self.client.get_activity_exercise_sets.return_value=self.original

    def prepare(self):
        return sync.prepare(self.day,[self.train],[self.watch])[1]

    def run_sync(self, write=True):
        with redirect_stdout(StringIO()):
            sync.sync(self.day,self.client,[self.train],write)

    def test_side_and_unchecked(self):
        sets=self.prepare()
        self.assertEqual(len(sets),1)
        self.assertEqual(sets[0]['weight'],24000)
        self.assertEqual(health.strength(self.train),(1,240,False))

    def test_ambiguous(self):
        with self.assertRaises(ValueError):
            sync.prepare(self.day,[self.train],[self.watch,self.watch])

    def test_time(self):
        self.watch['startTimeLocal']=self.day+' 18:11:00'
        with self.assertRaises(ValueError):
            self.prepare()

    def test_incomplete(self):
        self.move['truncated']=True
        with self.assertRaises(ValueError):
            self.prepare()

    def test_unknown_mapping(self):
        self.move['name']='未配置动作'
        with self.assertRaises(ValueError):
            self.prepare()

    def test_preview(self):
        self.run_sync(False)
        self.client.set_activity_exercise_sets.assert_not_called()

    def test_existing(self):
        self.original['exerciseSets'][0]['exercises'][0]['category']='SQUAT'
        with self.assertRaises(ValueError):
            self.run_sync()
        self.client.set_activity_exercise_sets.assert_not_called()

    def test_cancel(self):
        with patch('builtins.input',return_value=''):
            self.run_sync()
        self.client.set_activity_exercise_sets.assert_not_called()

    def test_write_and_verify(self):
        result=dict(exerciseSets=self.prepare())
        self.client.get_activity_exercise_sets.side_effect=[self.original,self.original,result]
        with patch('builtins.input',return_value=self.day),patch('sync.xunji.save_cache') as backup:
            self.run_sync()
        backup.assert_called_once()
        self.client.set_activity_exercise_sets.assert_called_once()
        self.assertEqual(self.client.get_activity_exercise_sets.call_count,3)

    def test_stale_preview(self):
        self.client.get_activity_exercise_sets.side_effect=[self.original,dict(exerciseSets=[])]
        with patch('builtins.input',return_value=self.day),self.assertRaises(ValueError):
            self.run_sync()
        self.client.set_activity_exercise_sets.assert_not_called()

    def test_duplicate(self):
        self.client.get_activity_exercise_sets.return_value=dict(exerciseSets=self.prepare())
        self.run_sync()
        self.client.set_activity_exercise_sets.assert_not_called()

    def test_superset(self):
        self.move.update(name='山羊挺身+平板蝴蝶收腹',sets=[dict(done=True,items=[
            dict(name=name,set=dict(done=False,reps=8)) for name in ['山羊挺身','平板蝴蝶收腹']])])
        self.assertEqual([s['setType'] for s in self.prepare()],['ACTIVE','REST','ACTIVE'])

    def test_demo_never_reads_local_runs(self):
        import demo
        with patch.object(demo.sports.health,'extra_runs',side_effect=AssertionError):
            info=demo.sports.snapshot(demo.sample(),demo=True)
        self.assertEqual(len(info['rows']),28)
        self.assertEqual(sum(r['lifts'] for r in info['rows'][-7:]),4)

    def test_readback_disagrees(self):
        with patch('builtins.input',return_value=self.day),patch('sync.xunji.save_cache'):
            with self.assertRaises(ValueError):
                self.run_sync()
        self.client.set_activity_exercise_sets.assert_called_once()
