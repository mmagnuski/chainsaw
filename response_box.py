"""Recover a Cedrus response pad without reopening the experiment's C-POD."""

from psychopy import core, event, visual


_DISCONNECT_ERRORS = {'IO_ERROR', 'INVALID_HANDLE', 'DEVICE_NOT_FOUND',
                      'DEVICE_NOT_OPENED', 'FAILED_TO_WRITE_DEVICE0'}


class ResponseBoxDisconnected(Exception):
    def __init__(self, pad, operation, error):
        super().__init__(f'{operation}: {error}')
        self.pad = pad


class RecoverableCedrusPad:
    """Keep the same pad reference for trials, instructions and breaks.

    Only the existing USB reads and RT reset are guarded. A reset on a screen
    flip defers the error to the next read, so PsychoPy completes the flip
    callback and Chainsaw logs the trigger it has already sent.
    """

    def __init__(self, device, settings):
        from ftd2xx import DeviceError

        self.device = device
        self.settings = settings
        self.held_keys = {}  # shared with the optional CedrusResponseBox interface
        self.pending_keys = []
        self._driver_error = DeviceError
        self._pending_reset_error = None
        self._serial = device.con.ftd2xx_con.serial
        self._baudrate = device.con.baudrate

    @property
    def response_queue(self):
        return self.device.response_queue

    def has_response(self):
        return self.device.has_response()

    def get_next_response(self):
        return self.device.get_next_response()

    def clear_response_queue(self):
        self.device.clear_response_queue()

    def poll_for_response(self):
        if self._pending_reset_error is not None:
            raise self._pending_reset_error
        try:
            self.device.poll_for_response()
        except self._driver_error as error:
            if str(error) not in _DISCONNECT_ERRORS:
                raise
            raise ResponseBoxDisconnected(self, 'read', error) from error

    def reset_rt_timer(self):
        try:
            self.device.reset_rt_timer()
        except self._driver_error as error:
            if str(error) not in _DISCONNECT_ERRORS:
                raise
            self._pending_reset_error = ResponseBoxDisconnected(self, 'RT reset', error)

    def initialize_timers(self):
        # Setup runs before the window exists. Report a startup failure at
        # the first screen that needs input, when we can display the prompt.
        try:
            self.device.reset_base_timer()
        except self._driver_error as error:
            if str(error) not in _DISCONNECT_ERRORS:
                raise
            self._pending_reset_error = ResponseBoxDisconnected(self, 'base timer reset', error)
            return
        self.reset_rt_timer()

    def _close_connection(self, connection):
        if not connection.ftd2xx_con:
            return
        try:
            connection.close()
        except self._driver_error as error:
            if str(error) not in _DISCONNECT_ERRORS:
                raise

    def _check_quit(self):
        quit_settings = self.settings.get('quit', {})
        if (quit_settings.get('enable')
                and event.getKeys(keyList=[quit_settings['button']])):
            core.quit()

    def _confirm_press(self):
        # Consume both edges so the test button cannot advance a screen or
        # answer the next trial. Releasing a button held before reconnecting
        # does not count as a test press.
        pressed = set()
        while True:
            self._check_quit()
            self.device.poll_for_response()
            while self.device.has_response():
                response = self.device.get_next_response()
                key = response['key']
                if response['port'] != 0 or key not in self.settings['resp_keys_box']:
                    continue
                if response['pressed']:
                    pressed.add(key)
                elif key in pressed:
                    return
            core.wait(0.01)

    def recover(self, window):
        """Show recovery prompts and reopen only this pad's FTDI serial number."""
        from pyxid2.internal import XidConnection

        if self.settings.get('language') == 'pl':
            reconnect = 'Odłączono przyciski odpowiedzi. Podłącz je ponownie.'
            confirm = 'Naciśnij i puść przycisk odpowiedzi, aby kontynuować.'
        else:
            reconnect = 'Response box disconnected. Reconnect the response box.'
            confirm = 'Press and release a response button to continue.'
        prompt = visual.TextStim(window, text=reconnect, height=0.045,
                                 wrapWidth=1.3, units='height')
        self._close_connection(self.device.con)
        while True:
            prompt.setText(reconnect)
            prompt.draw()
            window.flip()
            self._check_quit()
            # pyxid2 normally scans and opens every XID device, including the
            # C-POD. Reuse the known pad identity and baud rate instead.
            connection = XidConnection(self._serial, self._baudrate)
            ready = False
            try:
                if connection.open() and self._restore_pad(connection):
                    prompt.setText(confirm)
                    prompt.draw()
                    window.flip()
                    self._confirm_press()
                    connection.flush()
                    self.device.clear_response_queue()
                    self.held_keys.clear()
                    self.pending_keys.clear()
                    self._pending_reset_error = None
                    ready = True
                    return
            except self._driver_error as error:
                if str(error) not in _DISCONNECT_ERRORS:
                    raise
            finally:
                if not ready:
                    self._close_connection(connection)
            core.wait(0.5)

    def _restore_pad(self, connection):
        # The pad may have power-cycled into a different protocol. A fresh
        # connection also discards any partial USB packet from the old handle.
        mode = connection.send_xid_command('_c1', 5)
        if len(mode) != 5 or not mode.startswith(b'_xid'):
            return False
        if mode != b'_xid0':
            connection.send_xid_command('c10')
            connection.flush()
        device = self.device
        connection.set_using_stim_tracker_output(
            device.major_fw_version == 2 or device.product_id == b'S')
        connection.set_resp_packet_size(
            device.major_fw_version == 2 and device.product_id == b'S')
        if device.major_fw_version == 1:
            connection.send_xid_command('a10')
        device.con = connection
        device.clear_response_queue()
        device.reset_base_timer()
        device.reset_rt_timer()
        return True
