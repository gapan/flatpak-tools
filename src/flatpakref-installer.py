#!/usr/bin/python3
# vim:et:sta:sts=4:sw=4:ts=8:tw=79:

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Vte', '2.91')
from gi.repository import Gtk, GLib, Pango, Vte
import subprocess
import sys
import os
from urllib.parse import urlsplit, unquote

# Internationalization
import locale
import gettext
try:
    locale.setlocale(locale.LC_ALL, '')
except locale.Error:
    # unsupported locale, continue with the default one
    pass
locale.bindtextdomain("flatpakref-installer", "/usr/share/locale")
gettext.bindtextdomain("flatpakref-installer", "/usr/share/locale")
gettext.textdomain("flatpakref-installer")
_ = gettext.gettext

def get_usage():
    return _("USAGE:") + " flatpakref-installer file.flatpakref\n" + \
        "       flatpakref-installer flatpak+https://example.com/file.flatpakref"

def mimetype_is_flatpakref(filename):
    args = ['/usr/bin/xdg-mime', 'query', 'filetype', filename]
    process = subprocess.Popen(args, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE)
    output = process.communicate()[0].decode('utf8').strip()
    status = process.returncode
    if status == 0 and output == 'application/vnd.flatpak.ref':
        return True
    return False

def is_url(location):
    return location.startswith('https://')

def parse_location(arg):
    """
    Convert the command line argument to something that flatpak can install
    from: an https:// URL or the absolute path of a local file. Returns None
    if the argument doesn't point to a flatpakref file.
    """
    try:
        parts = urlsplit(arg)
    except ValueError:
        return None
    scheme = parts.scheme
    if scheme in ('flatpak+https', 'https'):
        if not parts.netloc or not parts.path.endswith('.flatpakref'):
            return None
        # The user is asked to trust the address, so don't accept anything
        # that could disguise it, like https://flathub.org@example.com/
        if '@' in parts.netloc or not arg.isascii() or not arg.isprintable():
            return None
        return parts._replace(scheme='https').geturl()
    # desktop environments may pass local files as file:// URIs
    if scheme == 'file':
        arg = unquote(parts.path)
    if not arg.endswith('.flatpakref'):
        return None
    return os.path.abspath(arg)

def check_args(args):
    if len(args) != 2 or parse_location(args[1]) is None:
        print(_("ERROR:") + " " + _("invalid arguments"))
        print()
        print(get_usage())
        # there is usually no visible terminal when started from a desktop
        if Gtk.init_check([])[0]:
            dialog = Gtk.MessageDialog(message_type=Gtk.MessageType.ERROR,
                buttons=Gtk.ButtonsType.CLOSE,
                text=_("ERROR:") + " " + _("invalid arguments"))
            dialog.format_secondary_text(get_usage())
            dialog.run()
            dialog.destroy()
        sys.exit(1)

def flatpak_search(app_id, remote):
    args = ['/usr/bin/flatpak', 'search',
        '--columns=name:f,description:f,application:f,version:f,remotes:f',
        app_id]
    process = subprocess.Popen(args, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE)
    output = process.communicate()[0].decode('utf8').splitlines()
    status = process.returncode
    d = None
    found = False
    if status == 0:
        for line in output:
            line = line.strip()
            try:
                name, description, res_app_id, version, res_remote = line.split('\t')
                found = True
            except ValueError:
                found = False
        if found and res_app_id == app_id and res_remote == remote:
            d = {'name': name,
                 'remote': remote,
                 'app_id': app_id,
                 'description': description,
                 'version': version}
            return True, d
    return False, d

def flatpakref_is_valid(flatpakref_file):
    if not mimetype_is_flatpakref(flatpakref_file):
        return False
    section_ok = False
    app_id = None
    with open(flatpakref_file, encoding='utf-8', errors='replace') as f:
        contents = f.readlines()
        for line in contents:
            line = line.strip()
            if line == '' or line.startswith('#'):
                pass
            elif line == '[Flatpak Ref]':
                section_ok = True
            if section_ok:
                if line.startswith('Name='):
                    app_id = line.partition('=')[2]
    if not section_ok or app_id is None:
        return False
    return True

class FlatpakrefInstaller:

    #
    # About dialog signals
    #
    def on_window_about_response(self, widget, data=None):
        self.window_about.hide()

    def on_window_about_delete_event(self, widget, event):
        self.window_about.hide()
        return True

    #
    # Error window signals
    #
    def on_button_error_exit_clicked(self, widget, data=None):
        self.gtk_main_quit()

    def on_window_error_delete_event(self, widget, event):
        self.gtk_main_quit()
        return True

    #
    # Installation window (main window) signals
    #
    def on_button_about_clicked(self, widget, data=None):
        self.window_about.show()

    def gtk_main_quit(self):
        Gtk.main_quit()

    def on_button_install_cancel_clicked(self, widget, data=None):
        self.window_confirm_cancel.show()

    def on_window_install_delete_event(self, widget, event):
        self.window_confirm_cancel.show()
        return True

    def on_vte_spawn_cb(self, terminal, pid, error, data=None):
        if error is None:
            return
        # there is no child process, so child-exited is never emitted
        self.window_confirm_cancel.hide()
        self.window_install.hide()
        self.label_error.set_text(
            _("There was an error while installing the Flatpak.") + \
                    " " + _("Installation cannot be completed.") + \
                    "\n\n" + error.message)
        self.window_error.show()

    def on_vte_child_exited_cb(self, terminal, status=None):
        self.box_vte.remove(self.vte_term)
        self.window_confirm_cancel.hide()
        self.window_install.hide()
        self.vte_term.destroy()
        if status == 0:
            self.window_success.show()
        else:
            if self.installation_cancelled_by_user:
                self.gtk_main_quit()
            else:
                # status is a wait status, not an exit code
                if os.WIFSIGNALED(status):
                    code = 128 + os.WTERMSIG(status)
                else:
                    code = os.WEXITSTATUS(status)
                self.label_error.set_text(
                    _("There was an error while installing the Flatpak.") + \
                            " " + _("Installation cannot be completed.") + \
                            "\n\n" + _("Error code:") + " " + str(code))
                self.window_error.show()

    #
    # Cancel confirmation window
    #
    def on_button_confirm_cancel_cancel_clicked(self, widget, data=None):
        self.window_confirm_cancel.hide()
        self.installation_cancelled_by_user = True
        self.box_vte.remove(self.vte_term)
        self.window_install.hide()
        self.vte_term.destroy()

    def on_button_confirm_cancel_continue_clicked(self, widget, data=None):
        self.window_confirm_cancel.hide()

    def on_window_confirm_cancel_delete_event(self, widget, event):
        self.window_confirm_cancel.hide()
        return True

    #
    # Install confirmation window (only for links)
    #
    def on_button_confirm_install_cancel_clicked(self, widget, data=None):
        self.gtk_main_quit()

    def on_button_confirm_install_install_clicked(self, widget, data=None):
        self.window_confirm_install.hide()
        self.start_installation()

    def on_window_confirm_install_delete_event(self, widget, event):
        self.gtk_main_quit()
        return True

    #
    # Success window
    #
    def on_button_success_exit_clicked(self, widget, data=None):
        self.gtk_main_quit()

    def on_window_success_delete_event(self, widget, event):
        self.gtk_main_quit()
        return True


    def __init__(self, location):
        builder = Gtk.Builder()
        builder.set_translation_domain("flatpakref-installer")
        # Use the .ui file next to the script when running from the source tree
        ui_file = os.path.join(os.path.dirname(os.path.realpath(__file__)),
            'flatpakref-installer.ui')
        if not os.path.exists(ui_file):
            ui_file = '/usr/share/flatpak-tools/flatpakref-installer.ui'
        builder.add_from_file(ui_file)
        self.window_main = builder.get_object('window_main')

        self.label_name = builder.get_object('label_name')
        self.label_description = builder.get_object('label_description')
        self.label_app_id = builder.get_object('label_app_id')
        self.label_version = builder.get_object('label_version')

        self.window_about=builder.get_object('window_about')

        self.window_error = builder.get_object('window_error')
        self.label_error = builder.get_object('label_error')

        self.window_install = builder.get_object('window_install')
        self.box_vte = builder.get_object('box_vte')
        self.installation_cancelled_by_user = False

        self.window_confirm_cancel = builder.get_object('window_confirm_cancel')

        self.window_confirm_install = \
            builder.get_object('window_confirm_install')
        self.label_confirm_install = \
            builder.get_object('label_confirm_install')

        self.window_success = builder.get_object('window_success')

        builder.connect_signals(self)

        self.location = location

        # Any website can link to a flatpakref, so ask before installing.
        # Remote files are downloaded and validated by flatpak itself.
        if is_url(location):
            self.label_confirm_install.set_text(
                _("Do you want to install the Flatpak from this address?") + \
                        "\n\n" + location + "\n\n" + \
                        _("Only continue if you trust its source."))
            builder.get_object('button_confirm_install_cancel').grab_focus()
            self.window_confirm_install.show()
            return

        if not flatpakref_is_valid(location):
            self.label_error.set_text(
                _("The Flatpak reference file is not valid.") + \
                        " " + _("Installation cannot be completed."))
            self.window_error.show()
            return

        self.start_installation()

    def start_installation(self):
        # Show vte window
        self.vte_term = Vte.Terminal()
        self.box_vte.add(self.vte_term)
        self.vte_term.set_sensitive(False)
        self.vte_term.set_size(100, 25)
        self.vte_term.set_font(Pango.FontDescription('Monospace 12'))
        self.vte_term.connect('child-exited', self.on_vte_child_exited_cb)
        self.vte_term.show()
        self.window_install.show()
        args = ['/usr/bin/flatpak', 'install', '-y', '--reinstall',
            '--or-update', '--from', self.location]
        self.vte_term.spawn_async(
            Vte.PtyFlags.DEFAULT, # Pty Flags
            os.environ['HOME'], # Working DIR
            args, # Command/BIN (argv)
            None, # Environmental Variables (envv)
            GLib.SpawnFlags.DEFAULT, # Spawn Flags
            None, None, # Child Setup
            GLib.MAXINT, # Timeout (-1 for indefinitely)
            None, # Cancellable
            self.on_vte_spawn_cb, # Callback
            None # User Data
        )


if __name__ == "__main__":
    check_args(sys.argv)
    app = FlatpakrefInstaller(parse_location(sys.argv[1]))
    #app.vte_term.show()
    Gtk.main()
