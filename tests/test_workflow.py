import unittest
from pathlib import Path
import yaml

class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.path=Path('.github/workflows/current_affairs.yml');self.doc=yaml.safe_load(self.path.read_text())
    def test_one_schedule_and_manual_dispatch(self):
        triggers=self.doc.get('on',self.doc.get(True));self.assertEqual(len(triggers['schedule']),1)
        self.assertIn('workflow_dispatch',triggers)
    def test_secrets_only_in_trusted_job(self):
        self.assertNotIn('secrets.',str(self.doc['jobs']['validate']))
        condition=self.doc['jobs']['publish']['if'];self.assertIn("github.event_name == 'schedule'",condition)
        self.assertIn("github.event_name == 'workflow_dispatch'",condition)
        self.assertNotIn('pull_request_target',self.path.read_text())
    def test_concurrency_timeout_permissions_and_cpu_lock(self):
        self.assertFalse(self.doc['concurrency']['cancel-in-progress'])
        self.assertEqual(self.doc['permissions'],{'contents':'read'})
        self.assertLessEqual(self.doc['jobs']['publish']['timeout-minutes'],180)
        lock=Path('requirements-ai.txt').read_text();self.assertIn('torch==2.6.0+cpu',lock)
        self.assertNotIn('nvidia-',lock);self.assertIn('--hash=sha256:',lock)
    def test_cache_has_exact_revision_and_excludes_credentials(self):
        from translation import REVISION
        cache=next(s for s in self.doc['jobs']['publish']['steps'] if s.get('id')=='model-cache')
        self.assertIn(REVISION,cache['with']['key']);self.assertIn('runner.os',cache['with']['key'])
        self.assertNotIn('hf-home',cache['with']['path']);self.assertNotIn('restore-keys',cache['with'])
    def test_entrypoints_exist_and_no_shell_input_interpolation(self):
        self.assertTrue(Path('scripts/run_job.py').is_file())
        self.assertNotIn('${{ inputs.', '\n'.join(s.get('run','') for s in self.doc['jobs']['publish']['steps']))

if __name__=='__main__':unittest.main()
