"""Small Windows action boundary. Model output is always untrusted input."""
import ctypes
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import subprocess
from datetime import datetime
from urllib.parse import unquote, urlsplit

APPS = ('chrome', 'notepad', 'calculator', 'file_explorer')


def _tool(name, description, properties, required):
    return {'type': 'function', 'function': {'name': name, 'description': description,
            'parameters': {'type': 'object', 'properties': properties,
                           'required': required, 'additionalProperties': False}}}


TOOLS = [
    _tool('open_application', 'Open an approved application without files or arguments.',
          {'application': {'type': 'string', 'enum': list(APPS)}}, ['application']),
    _tool('open_website', 'Open a public HTTPS website in the default browser.',
          {'url': {'type': 'string'}}, ['url']),
    _tool('local_datetime', 'Read the current local date, time and UTC offset.', {}, []),
    _tool('system_information', 'Read OS version, architecture and logical CPU count only.', {}, []),
]


def validate_url(value, *, allow_http=False):
    if not isinstance(value, str) or len(value) > 2048 or re.search(r'[\s\\\x00-\x1f\x7f]', value):
        raise ValueError('Use a valid public HTTPS URL.')
    # Reject encoded control characters too, including nested percent escaping.
    if re.search(r'%(?:0[0-9a-f]|1[0-9a-f]|7f|25)', value, re.I):
        raise ValueError('Encoded controls are not allowed.')
    try:
        parts = urlsplit(value)
        host = parts.hostname
        if parts.scheme not in (('http', 'https') if allow_http else ('https',)) or not host or parts.username is not None or parts.password is not None:
            raise ValueError()
        if parts.port not in (None, 443 if parts.scheme == "https" else 80):
            raise ValueError()
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            host = host.encode('idna').decode('ascii')
            if len(host) > 253 or '.' not in host or host.endswith(('.localhost', '.local', '.internal')):
                raise ValueError()
            if any(not re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', label)
                   for label in host.split('.')) or not re.fullmatch(r'[a-zA-Z]{2,63}|xn--[a-zA-Z0-9-]+', host.split('.')[-1]):
                raise ValueError()
        else:
            if not address.is_global or address.is_multicast:
                raise ValueError()
    except (ValueError, UnicodeError):
        raise ValueError('Use a public HTTPS URL without credentials or a custom port.') from None
    return value


class DesktopActions:
    def __init__(self, confirm_navigation=False):
        self.confirm_navigation = confirm_navigation

    def execute(self, name, arguments, *, explicit_navigation=False):
        try:
            if isinstance(arguments, str):
                arguments = json.loads(arguments)
            if not isinstance(arguments, dict):
                raise ValueError('Arguments must be an object.')
            expected = {'open_application': {'application'}, 'open_website': {'url'},
                        'local_datetime': set(), 'system_information': set()}
            if name not in expected or set(arguments) != expected[name]:
                raise ValueError('That operation or its arguments are not approved.')
            if name == 'open_application':
                app = arguments['application']
                if not isinstance(app, str) or app not in APPS:
                    raise ValueError('That application is not approved.')
                self._open_application(app)
                return {'ok': True, 'message': f'I have launched {app.replace("_", " ")}.',
                        'detail': 'Windows accepted the launch request; window visibility is not verified.'}
            if name == 'open_website':
                url = validate_url(arguments['url'], allow_http=explicit_navigation)
                target = urlsplit(url)
                path = unquote(target.path)
                if re.search(r"\.(?:exe|msi|msix|bat|cmd|ps1|com|scr|lnk|zip|rar|7z|dmg|apk)(?:[/;]|$)", path, re.I):
                    return {"ok": False, "message": "I can open a webpage. Direct download and installer links are blocked."}
                sensitive = bool(target.query or target.fragment or re.search(
                    r"(?:^|/)(?:downloads?|checkout|payment|purchase|delete|logout|signout|transfer|authorize|oauth|install)(?:[/;. -]|$)",
                    path, re.I))
                self._require_windows()
                if (self.confirm_navigation or not explicit_navigation or sensitive) and not self._confirm_website(url):
                    return {"ok": False, "message": "Website opening cancelled; I have not opened it."}
                os.startfile(url)
                return {'ok': True, 'message': 'I have sent the website to your default browser.',
                        'detail': 'Page loading is not verified.'}
            if name == 'local_datetime':
                return {'ok': True, 'message': datetime.now().astimezone().isoformat(timespec='seconds')}
            return {'ok': True, 'message': {'os': platform.system(), 'version': platform.release(),
                    'architecture': platform.machine(), 'logical_cpus': os.cpu_count()}}
        except (ValueError, TypeError):
            return {'ok': False, 'message': 'That request was rejected: only approved applications, public HTTPS websites, local time and basic system information are available.'}
        except (OSError, RuntimeError):
            return {'ok': False, 'message': 'Windows could not complete the action. The application may be unavailable, or this may not be a Windows session.'}

    @staticmethod
    def _confirm_website(url):
        # Browser navigation can trigger account-side effects; always ask locally.
        # MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2: default to No.
        return ctypes.windll.user32.MessageBoxW(
            None, f"Open this website in your browser?\n\n{url}\n\n"
            "Links may trigger downloads or account actions. Continue only if you trust it.",
            "SILAS — Confirm website", 0x124) == 6

    @staticmethod
    def _require_windows():
        if platform.system() != 'Windows':
            raise RuntimeError('Windows required')

    def _open_application(self, app):
        self._require_windows()
        # Never search PATH, accept model paths, or pass model-supplied arguments.
        root = Path(os.environ.get('SystemRoot', r'C:\Windows'))
        fixed = {'notepad': root / 'System32' / 'notepad.exe',
                 'calculator': root / 'System32' / 'calc.exe',
                 'file_explorer': root / 'explorer.exe'}
        if app == 'chrome':
            executable = self._chrome_executable()
        else:
            executable = fixed[app]
        subprocess.Popen([str(executable)], shell=False)


    @staticmethod
    def _chrome_executable():
        candidates = [Path(os.environ.get(key, default)) / 'Google/Chrome/Application/chrome.exe'
                      for key, default in [('ProgramFiles', r'C:\Program Files'),
                                           ('ProgramFiles(x86)', r'C:\Program Files (x86)'),
                                           ('LOCALAPPDATA', str(Path.home() / 'AppData/Local'))]]
        executable = next((path for path in candidates if path.is_file()), None)
        if executable is None:
            raise OSError('Chrome unavailable')
        return executable

    def open_music_chrome(self, url):
        self._require_windows()
        if url != "https://music.youtube.com":
            raise ValueError("Unexpected music URL")
        subprocess.Popen([str(self._chrome_executable()), url], shell=False)
