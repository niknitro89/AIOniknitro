import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from resilience import ResilientService, retry_delay


class Recovery(unittest.TestCase):
    def test_backoff_is_bounded_and_success_restores_interval(self):
        self.assertEqual([retry_delay(n, 1800) for n in range(6)], [1800, 60, 120, 240, 300, 300])
        self.assertEqual(retry_delay(3, 60), 60)

    def test_retry_after_network_failure_and_return_to_normal(self):
        service = object.__new__(ResilientService)
        service.stopping = Mock()
        service.stopping.is_set.side_effect = [False, False, False, True]
        service.wake = Mock()
        service.refresh = Mock(side_effect=[OSError('offline'), None, None])
        service.status = Mock(side_effect=[{'catalogs': [{'error': 'offline'}]}, {'catalogs': [{'error': ''}]}])
        service.config = Mock(return_value={'refreshMinutes': 30})
        service.loop()
        self.assertEqual([c.args[0] for c in service.wake.wait.call_args_list], [60, 120, 1800])

    def test_watchdog_restarts_only_after_three_failures(self):
        service = object.__new__(ResilientService)
        service.stopping = Mock()
        service.stopping.wait.return_value = False
        service.stopping.is_set.return_value = False
        with patch('resilience.urllib.request.urlopen', side_effect=OSError('down')) as probe, patch('resilience.os._exit', side_effect=SystemExit) as restart:
            with self.assertRaises(SystemExit):
                service.watchdog(Mock())
            self.assertEqual(probe.call_count, 3)
            restart.assert_called_once_with(1)


if __name__ == '__main__':
    unittest.main()
