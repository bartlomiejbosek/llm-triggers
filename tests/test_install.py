"""Testy instalatora bez sieci i bez zmian w prawdziwym katalogu domowym."""

from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="llm-triggers-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home with spaces $literal"
        self.home.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "install.log"
        self.cache_log = self.root / "cache.log"
        self.env = {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "TMPDIR": str(self.root),
            "INSTALL_LOG": str(self.log),
            "CACHE_LOG": str(self.cache_log),
            "LC_ALL": "C.UTF-8",
        }
        # Tylko te narzędzia są prawdziwe; CLI i sieć są zawsze atrapami.
        for command in ("bash", "sh", "readlink", "dirname", "grep", "mktemp", "rm", "mkdir", "chmod", "ln"):
            (self.bin / command).symlink_to(shutil.which(command))
        self.executable(self.bin / "npm", r'''
printf 'npm %s\n' "$*" >>"$INSTALL_LOG"
cache_dir=${npm_config_cache:-"$HOME/.npm"}
while (($#)); do
    case $1 in
        --cache) cache_dir=$2; shift ;;
    esac
    shift
done
if [[ ${SIMULATE_AFS:-0} == 1 && $cache_dir == "$HOME"/* ]]; then
    printf 'npm ERR! code EXDEV\n' >&2
    exit 18
fi
printf '%s\n' "$cache_dir" >"$CACHE_LOG"
# Katalog musi istnieć przed wywołaniem npm i zostać posprzątany z zawartością.
printf 'cache probe\n' >"$cache_dir/probe"
read -r ignored || true
[[ ${NPM_STATUS:-0} == 0 ]] || exit "$NPM_STATUS"
[[ ${SKIP_BINARY:-0} == 0 ]] || exit 0
binary=$HOME/.local/bin/codex
target=../lib/node_modules/@openai/codex/bin/codex.js
if [[ -e $binary || -L $binary ]]; then
    if [[ ! -L $binary || $(readlink -- "$binary") != "$target" ]]; then
        printf 'npm ERR! code EEXIST\n' >&2
        exit 17
    fi
fi
mkdir -p "$HOME/.local/bin" "$HOME/.local/lib/node_modules/@openai/codex/bin"
printf '#!/bin/bash\n# release: %s\nexit 0\n' "${MOCK_RELEASE:-1}" >"$HOME/.local/lib/node_modules/@openai/codex/bin/codex.js"
chmod +x "$HOME/.local/lib/node_modules/@openai/codex/bin/codex.js"
ln -sf -- "$target" "$binary"
''')
        self.executable(self.bin / "curl", r'''
printf 'curl %s\n' "$*" >>"$INSTALL_LOG"
[[ $# == 4 && $1 == -fsSL && $3 == -o ]] || exit 2
if [[ $2 == https://chatgpt.com/codex/install.sh ]]; then
    printf '%s\n' \
        'set -eu' \
        'printf "codex-installer\n" >>"$INSTALL_LOG"' \
        '[ "$#" = 2 ] && [ "$1" = --release ] && [ "$2" = latest ]' \
        '[ "$CODEX_NON_INTERACTIVE" = 1 ]' \
        '[ "$CODEX_INSTALL_DIR" = "$HOME/.local/bin" ]' \
        'read -r ignored || true' \
        '[ "${CODEX_STATUS:-0}" = 0 ] || exit "$CODEX_STATUS"' \
        'release_dir=${CODEX_HOME:-$HOME/.codex}/packages/standalone/releases/mock-${MOCK_RELEASE:-2}' \
        'mkdir -p "$release_dir/bin"' \
        'printf "#!/bin/sh\n# release: %s\nexit 0\n" "${MOCK_RELEASE:-2}" >"$release_dir/bin/codex"' \
        'chmod +x "$release_dir/bin/codex"' \
        'ln -sfn -- "$release_dir" "${CODEX_HOME:-$HOME/.codex}/packages/standalone/current"' >"$4"
    exit "${CURL_STATUS:-0}"
fi
[[ $2 == https://claude.ai/install.sh ]] || exit 2
printf '%s\n' \
    'printf "claude-installer\n" >>"$INSTALL_LOG"' \
    'read -r ignored || true' \
    '[[ ${CLAUDE_STATUS:-0} == 0 ]] || exit "$CLAUDE_STATUS"' \
    '[[ ${SKIP_BINARY:-0} == 0 ]] || exit 0' \
    'mkdir -p "$HOME/.local/bin"' \
    'printf "#!/bin/bash\n# release: %s\nexit 0\n" "${MOCK_RELEASE:-1}" >"$HOME/.local/bin/claude"' \
    'chmod +x "$HOME/.local/bin/claude"' >"$4"
exit "${CURL_STATUS:-0}"
''')

    def executable(self, path, body="exit 0\n"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/bash\nset -eu\n" + body)
        path.chmod(0o755)

    def run_script(self, name="install.sh", answers="", args=()):
        return subprocess.run(
            [str(self.bin / "bash"), str(REPO / name), *args],
            input=answers, text=True, capture_output=True, env=self.env, timeout=10,
        )

    def install_log(self):
        return self.log.read_text() if self.log.exists() else ""

    def npm_codex(self):
        self.executable(self.home / ".local/lib/node_modules/@openai/codex/bin/codex.js")
        binary = self.home / ".local/bin/codex"
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.symlink_to("../lib/node_modules/@openai/codex/bin/codex.js")
        return binary

    def standalone_codex(self, *, relative=False):
        codex_root = Path(self.env.get("CODEX_HOME", self.home / ".codex"))
        standalone = codex_root / "packages/standalone"
        self.executable(standalone / "releases/old/bin/codex")
        (standalone / "current").symlink_to("releases/old")
        binary = self.home / ".local/bin/codex"
        binary.parent.mkdir(parents=True, exist_ok=True)
        target = ("../../.codex/packages/standalone/current/bin/codex" if relative
                  else standalone / "current/bin/codex")
        binary.symlink_to(target)
        return binary

    def test_existing_programs_are_updated_without_confirmation(self):
        for cli in ("codex", "claude"):
            self.executable(self.bin / cli)
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Zainstalować", result.stdout)
        self.assertEqual(result.stdout.count("Zaktualizowano"), 2)
        self.assertEqual(self.install_log().count("npm"), 1)
        self.assertEqual(self.install_log().count("claude-installer"), 1)

    def test_local_programs_are_found_and_path_configuration_is_idempotent(self):
        self.npm_codex()
        self.executable(self.home / ".local/bin/claude")
        first = self.run_script()
        bashrc = (self.home / ".bashrc").read_text()
        second = self.run_script()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertNotIn("Zainstalować", first.stdout + second.stdout)
        self.assertEqual(bashrc, (self.home / ".bashrc").read_text())
        self.assertEqual(self.install_log().count("npm"), 2)
        self.assertEqual(self.install_log().count("claude-installer"), 2)
        shell = subprocess.run(
            [str(self.bin / "bash"), "-c",
             'source "$HOME/.bashrc"; command -v codex claude mycodex myclaude'],
            env=self.env, text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(shell.returncode, 0, shell.stderr)
        self.assertEqual(len(shell.stdout.splitlines()), 4)

    def test_refusal_empty_answer_invalid_answer_and_eof_do_not_install(self):
        for answers in ("n\nnie\n", "\n\n", "maybe\nwhatever\n", "", "yes"):
            with self.subTest(answers=answers):
                result = self.run_script(answers=answers)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.count("Pominięto instalację"), 2)
                self.assertEqual(self.install_log(), "")

    def test_confirmation_installs_both_and_repeat_run_updates_them(self):
        result = self.run_script(answers="TAK\nyes\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("Zainstalowano"), 2)
        log = self.install_log()
        self.assertIn(f"npm install --global --prefix {self.home}/.local --cache /tmp/llm-triggers-codex.", log)
        self.assertIn(" @openai/codex@latest\n", log)
        self.assertIn("claude-installer\n", log)
        for cli in ("codex", "claude"):
            self.assertIn("# release: 1", (self.home / ".local/bin" / cli).read_text())
        self.env["MOCK_RELEASE"] = "2"
        repeated = self.run_script()
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertNotIn("Zainstalować", repeated.stdout)
        self.assertEqual(repeated.stdout.count("Zaktualizowano"), 2)
        self.assertEqual(self.install_log().count("npm"), 2)
        self.assertEqual(self.install_log().count("claude-installer"), 2)
        for cli in ("codex", "claude"):
            self.assertIn("# release: 2", (self.home / ".local/bin" / cli).read_text())

    def test_each_program_requires_its_own_confirmation(self):
        result = self.run_script(answers="n\nt\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("npm", self.install_log())
        self.assertIn("claude-installer", self.install_log())
        result = self.run_script(answers="Y\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.install_log().count("npm"), 1)
        self.assertEqual(self.install_log().count("claude-installer"), 2)

    def test_update_does_not_consume_confirmation_for_missing_program(self):
        self.npm_codex()
        result = self.run_script(answers="t\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Zaktualizowano codex", result.stdout)
        self.assertIn("Zainstalowano claude", result.stdout)
        self.assertEqual(result.stdout.count("Zainstalować"), 1)

    def test_refusing_missing_program_does_not_block_update_of_other_program(self):
        self.executable(self.home / ".local/bin/claude")
        result = self.run_script(answers="n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("npm", self.install_log())
        self.assertIn("Pominięto instalację codex", result.stdout)
        self.assertIn("Zaktualizowano claude", result.stdout)

    def test_failed_update_is_reported_even_if_old_program_is_still_available(self):
        self.npm_codex()
        self.executable(self.home / ".local/bin/claude")
        self.env["NPM_STATUS"] = "23"
        result = self.run_script()
        self.assertEqual(result.returncode, 1)
        self.assertIn("aktualizacja codex nie powiodła się", result.stderr)
        self.assertNotIn("Zaktualizowano codex", result.stdout)
        self.assertIn("Zaktualizowano claude", result.stdout)
        self.assertTrue((self.home / ".local/bin/codex").exists())
        self.assertFalse(Path(self.cache_log.read_text().strip()).exists())

    def test_standalone_codex_updates_without_npm_and_preserves_cli_confirmation(self):
        binary = self.standalone_codex()
        original_link = binary.readlink()
        (self.bin / "npm").unlink()
        result = self.run_script(answers="t\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Zaktualizowano codex", result.stdout)
        self.assertIn("Zainstalowano claude", result.stdout)
        self.assertEqual(result.stdout.count("Zainstalować"), 1)
        self.assertIn("# release: 2", binary.read_text())
        self.assertEqual(binary.readlink(), original_link)
        self.env["MOCK_RELEASE"] = "3"
        repeated = self.run_script()
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertIn("# release: 3", binary.read_text())
        self.assertNotIn("npm", self.install_log())
        self.assertEqual(self.install_log().count("codex-installer"), 2)
        self.assertEqual(list(self.root.glob("tmp.*")), [])

    def test_standalone_codex_is_recognized_through_relative_symlinks(self):
        binary = self.standalone_codex(relative=True)
        result = self.run_script(answers="n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("# release: 2", binary.read_text())
        self.assertNotIn("npm", self.install_log())

    def test_standalone_codex_respects_custom_codex_home(self):
        self.env["CODEX_HOME"] = str(self.home / "custom codex")
        binary = self.standalone_codex()
        result = self.run_script(answers="n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("# release: 2", binary.read_text())
        self.assertFalse((self.home / ".codex").exists())

    def test_failed_standalone_update_preserves_old_binary_and_updates_claude(self):
        binary = self.standalone_codex()
        old_target = binary.resolve()
        old_content = binary.read_bytes()
        self.executable(self.home / ".local/bin/claude")
        for variable in ("CURL_STATUS", "CODEX_STATUS"):
            with self.subTest(variable=variable):
                self.env[variable] = "22"
                result = self.run_script()
                del self.env[variable]
                self.assertEqual(result.returncode, 1)
                self.assertIn("aktualizacja codex nie powiodła się", result.stderr)
                self.assertNotIn("Zaktualizowano codex", result.stdout)
                self.assertEqual(binary.resolve(), old_target)
                self.assertEqual(binary.read_bytes(), old_content)
                self.assertNotIn("npm", self.install_log())
                self.assertEqual(list(self.root.glob("tmp.*")), [])
                if variable == "CURL_STATUS":
                    self.assertNotIn("codex-installer", self.install_log())
                else:
                    self.assertIn("Zaktualizowano claude", result.stdout)

    def test_standalone_codex_requires_curl_without_falling_back_to_npm(self):
        binary = self.standalone_codex()
        old_target = binary.resolve()
        (self.bin / "curl").unlink()
        result = self.run_script(answers="n\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("wymaga curl", result.stderr)
        self.assertEqual(binary.resolve(), old_target)
        self.assertEqual(self.install_log(), "")

    def test_inactive_standalone_install_does_not_change_npm_update_method(self):
        binary = self.standalone_codex()
        binary.unlink()
        self.npm_codex()
        result = self.run_script(answers="n\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("npm install", self.install_log())
        self.assertNotIn("codex-installer", self.install_log())

    def test_failed_codex_install_does_not_block_claude(self):
        self.env["NPM_STATUS"] = "23"
        result = self.run_script(answers="t\nt\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("instalacja codex nie powiodła się", result.stderr)
        self.assertIn("Zainstalowano claude", result.stdout)
        self.assertFalse(Path(self.cache_log.read_text().strip()).exists())

    def test_codex_cache_is_local_even_when_home_tmpdir_and_npm_cache_are_on_afs(self):
        self.env["SIMULATE_AFS"] = "1"
        self.env["TMPDIR"] = str(self.home)
        self.env["npm_config_cache"] = str(self.home / ".npm")
        result = self.run_script(answers="t\nn\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Zainstalowano codex", result.stdout)
        cache_dir = Path(self.cache_log.read_text().strip())
        self.assertEqual(cache_dir.parent, Path("/tmp"))
        self.assertFalse(cache_dir.exists())
        self.assertFalse((self.home / ".npm").exists())
        self.assertTrue((self.home / ".local/bin/codex").exists())

    def test_failed_cache_creation_does_not_run_npm(self):
        (self.bin / "mktemp").unlink()
        self.executable(self.bin / "mktemp", "exit 1\n")
        result = self.run_script(answers="t\nn\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("instalacja codex nie powiodła się", result.stderr)
        self.assertEqual(self.install_log(), "")

    def test_failed_download_is_not_executed_and_temporary_file_is_removed(self):
        self.env["CURL_STATUS"] = "22"
        result = self.run_script(answers="n\nt\n")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("claude-installer", self.install_log())
        self.assertIn("instalacja claude nie powiodła się", result.stderr)
        self.assertEqual(list(self.root.glob("tmp.*")), [])

    def test_failed_claude_installer_is_reported(self):
        self.env["CLAUDE_STATUS"] = "24"
        result = self.run_script(answers="n\nt\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("instalacja claude nie powiodła się", result.stderr)
        self.assertEqual(list(self.root.glob("tmp.*")), [])

    def test_missing_installer_dependencies_are_reported(self):
        for command in ("npm", "curl"):
            (self.bin / command).unlink()
        result = self.run_script(answers="t\nt\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("wymaga npm", result.stderr)
        self.assertIn("wymaga curl", result.stderr)
        self.assertEqual(self.install_log(), "")

    def test_success_requires_program_to_be_available_after_install(self):
        self.env["SKIP_BINARY"] = "1"
        result = self.run_script(answers="t\nt\n")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.count("po instalacji nadal brak programu"), 2)
        self.assertNotIn("Zainstalowano", result.stdout)

    def test_launchers_only_report_missing_cli_without_installing(self):
        for cli in ("codex", "claude"):
            with self.subTest(cli=cli):
                result = self.run_script(f"my{cli}", answers="t\n", args=("projekt",))
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"Brak programu: {cli}", result.stderr)
                self.assertIn("install.sh", result.stderr)
                self.assertNotIn("Zainstalować", result.stdout)
                self.assertFalse((self.home / f".my{cli}").exists())
        self.assertEqual(self.install_log(), "")


if __name__ == "__main__":
    unittest.main()
