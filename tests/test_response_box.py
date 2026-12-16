"""Exercise Cedrus recovery without opening any USB devices or windows."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

try:
    from ftd2xx import DeviceError
    import pyxid2
except (ImportError, OSError) as error:
    raise unittest.SkipTest('Cedrus driver unavailable') from error

from chainsaw import io_utils
from chainsaw.exp_utils import Experiment
from chainsaw.instructions import Instructions
from chainsaw.response_box import RecoverableCedrusPad, ResponseBoxDisconnected


def button(key, down, port=0):
    return dict(key=key, pressed=down, time=350, port=port)


class Pad:
    major_fw_version = 2
    product_id = b'2'

    def __init__(self):
        self.con = Mock(baudrate=115200, ftd2xx_con=SimpleNamespace(serial=b'RB123'))
        self.response_queue = []
        self.reads = iter(())
        self.reset_base_timer = Mock()
        self.reset_rt_timer = Mock()

    def __str__(self):
        return 'Cedrus RB-740'

    def is_response_device(self):
        return True

    def poll_for_response(self):
        item = next(self.reads)
        if isinstance(item, Exception):
            raise item
        if item is not None:
            self.response_queue.append(item)

    def get_next_response(self):
        return self.response_queue.pop(0)

    def has_response(self):
        return bool(self.response_queue)

    def clear_response_queue(self):
        self.response_queue.clear()


class ButtonMappingTests(unittest.TestCase):
    def test_rb540_layout_with_and_without_recovery(self):
        con = Mock(baudrate=115200, ftd2xx_con=SimpleNamespace(serial=b'RB'))
        con.send_xid_command.side_effect = [b'2', b'1', b'2']
        pad = pyxid2.XidDevice(con)
        con.send_xid_command.side_effect = None
        original_map = pad.keymap
        for settings in (None, {'resp_keys_box': [2, 3]}):
            io_utils.set_up_response_box(xid_devices=[pad], recovery_settings=settings)
            self.assertEqual([pad.keymap[i] for i in (3, 4, 5)], [2, 3, 4])
            self.assertEqual(original_map[4], 2)
            io_utils.set_up_response_box(xid_devices=[pad], recovery_settings=settings,
                                         rb540_as_rb844=False)
            self.assertEqual(pad.keymap, original_map)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.raw = Pad()
        self.settings = {'resp_keys_box': [2, 3]}
        self.pad = RecoverableCedrusPad(self.raw, self.settings)

    def test_only_pad_disconnect_errors_are_translated(self):
        for status in (1, 2, 3, 4):
            self.raw.reads = iter([DeviceError(status)])
            with self.assertRaises(ResponseBoxDisconnected):
                io_utils.getKeys(self.pad)
        for operation in (self.pad.poll_for_response, self.pad.reset_rt_timer):
            self.raw.reads = iter([DeviceError(6)])
            self.raw.reset_rt_timer.side_effect = DeviceError(6)
            with self.assertRaisesRegex(DeviceError, 'INVALID_PARAMETER'):
                operation()
        exp = SimpleNamespace(trigger_device=Mock())
        exp.trigger_device.activate_line.side_effect = DeviceError(4)
        with self.assertRaises(DeviceError):
            io_utils.send_trigger_cpod(exp, 240, self.pad)

    def test_same_pad_retries_unplug_during_confirmation(self):
        original = self.raw.con
        wrapper = io_utils.CedrusResponseBox(self.pad)
        wrapper.pressed[2] = object()
        wrapper._pending.append(object())
        self.raw.reset_rt_timer.side_effect = [DeviceError(4), None, None]
        self.pad.reset_rt_timer()
        with self.assertRaisesRegex(ResponseBoxDisconnected, 'RT reset'):
            self.pad.poll_for_response()
        absent = Mock(ftd2xx_con=0)
        absent.open.return_value = False
        first, second = Mock(), Mock()
        first.send_xid_command.return_value = b'_xid0'
        second.send_xid_command.return_value = b'_xid1'
        self.raw.reads = iter([button(3, True), DeviceError(4), button(3, False),
                               button(4, True), button(4, False),
                               button(2, True, 1), button(2, False, 1),
                               button(2, True), button(2, False), None])
        with patch('pyxid2.internal.XidConnection', side_effect=[absent, first, second]) as open_pad, \
                patch('pyxid2.get_xid_devices') as scan, \
                patch('chainsaw.response_box.visual.TextStim'), \
                patch('chainsaw.response_box.core.wait'):
            self.pad.recover(Mock())
        self.assertEqual(open_pad.call_args_list, [call(b'RB123', 115200)] * 3)
        original.close.assert_called_once_with()
        first.close.assert_called_once_with()
        second.close.assert_not_called()
        scan.assert_not_called()
        second.send_xid_command.assert_any_call('c10')
        self.assertIs(self.raw.con, second)
        self.assertEqual(wrapper.pressed, {})
        self.assertEqual(wrapper._pending, [])
        self.assertEqual(io_utils.getKeys(self.pad), [])

    def test_startup_fault_recovers_at_first_input(self):
        self.raw.reset_base_timer.side_effect = DeviceError(4)
        cpod = object()
        devices = [self.raw, cpod]
        pad, trigger_devices = io_utils.set_up_response_box(
            xid_devices=devices, recovery_settings=self.settings)
        self.assertIs(trigger_devices, devices)
        with self.assertRaisesRegex(ResponseBoxDisconnected, 'base timer reset'):
            io_utils.clear_buffer(pad)
        self.raw.reset_rt_timer.assert_not_called()

    def test_instructions_and_breaks_redraw(self):
        window, image = Mock(), Mock()
        instructions = Instructions(window, [], self.pad, navigation={3: 'next'})
        instructions.pages = [image]
        for fault in ([DeviceError(4)], [None, DeviceError(4)]):
            self.raw.reads = iter(fault + [None, button(3, True)])
            with patch.object(self.pad, 'recover') as recover:
                self.assertEqual(instructions.show_page(), 'next')
            self.assertEqual(image.draw.call_count, 2)
            recover.assert_called_once_with(window)
            image.draw.reset_mock()
        self.raw.reads = iter([DeviceError(4), button(3, True)])
        task = SimpleNamespace(window=window, response_device=self.pad, triggers={'break': 153},
                               times={}, check_quit=Mock(), send_trigger=Mock())
        with patch.object(self.pad, 'recover'):
            Experiment.present_break(task, img=image)
        self.assertEqual(image.draw.call_count, 2)
        window.callOnFlip.assert_called_once_with(task.send_trigger, task, 153, clock=None)
        self.raw.reads = iter([DeviceError(4), button(3, True)])
        with patch.object(self.pad, 'recover') as recover, \
                patch.object(io_utils.visual, 'TextStim'), patch.object(io_utils.visual, 'Pie'):
            io_utils.forced_break(window, self.pad, time_min=0)
        recover.assert_called_once_with(window)

    def test_healthy_poll_does_exactly_the_original_io(self):
        self.raw.poll_for_response = Mock()
        with patch('chainsaw.response_box.core.wait') as wait, \
                patch('pyxid2.internal.XidConnection') as reconnect:
            for _ in range(10):
                self.assertEqual(io_utils.getKeys(self.pad), [])
            self.pad.reset_rt_timer()
        self.assertEqual(self.raw.poll_for_response.call_count, 10)
        self.raw.reset_rt_timer.assert_called_once_with()
        wait.assert_not_called()
        reconnect.assert_not_called()
