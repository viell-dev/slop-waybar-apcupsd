#!/usr/bin/env python3

import json
import os
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


REPO_DIR = Path(__file__).resolve().parent.parent
MODULE = REPO_DIR / "src" / "ups-status.sh"
SETTINGS = ("WARNING_CHARGE", "CRITICAL_CHARGE", "DEBUG", "DEBUG_LOG")

# A full report in apcupsd's own layout, for a UPS with a worn battery.
FULL_REPORT = """\
APC      : 001,036,0885
DATE     : 2026-01-01 12:00:00 +0000  
HOSTNAME : example
VERSION  : 3.14.14 (31 May 2016) unknown
UPSNAME  : example
CABLE    : USB Cable
DRIVER   : USB UPS Driver
UPSMODE  : Stand Alone
STARTTIME: 2026-01-01 11:00:00 +0000  
MODEL    : Back-UPS ES 850G2 
STATUS   : ONLINE REPLACEBATT 
LINEV    : 229.0 Volts
LOADPCT  : 73.0 Percent
BCHARGE  : 100.0 Percent
TIMELEFT : 5.3 Minutes
MBATTCHG : 5 Percent
MINTIMEL : 3 Minutes
BATTV    : 13.6 Volts
XOFFBATT : N/A
STATFLAG : 0x05000088
END APC  : 2026-01-01 12:00:00 +0000  
"""


def build_status_output(
    *,
    status="ONLINE",
    bcharge="100.0 Percent",
    loadpct="12.0 Percent",
    timeleft="45.0 Minutes",
    linev="230.0 Volts",
):
    """Build an apcaccess report, leaving out the fields that are None."""
    fields = {
        "STATUS": status,
        "BCHARGE": bcharge,
        "LOADPCT": loadpct,
        "TIMELEFT": timeleft,
        "LINEV": linev,
    }
    return "".join(f"{key:<9}: {value}\n" for key, value in fields.items() if value is not None)


class UpsStatusTestCase(unittest.TestCase):
    maxDiff = None

    def run_module(
        self,
        *,
        apcaccess_output=None,
        apcaccess_exit_code=0,
        apcaccess_stderr=None,
        extra_env=None,
        capture_debug_log=False,
        expected_stderr="",
    ):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            mock_apcaccess = temp_path / "apcaccess"
            mock_output = temp_path / "apcaccess-status.txt"
            mock_error = temp_path / "apcaccess-stderr.txt"
            debug_log = temp_path / "debug.log"
            payload = apcaccess_output or ""
            mock_output.write_text(payload)
            mock_error.write_text(apcaccess_stderr or "")

            mock_apcaccess.write_text(
                textwrap.dedent(
                    f"""\
                    #!/usr/bin/env bash
                    set -euo pipefail

                    if [[ "$#" -ne 0 ]]; then
                        exit 1
                    fi

                    if [[ "{apcaccess_exit_code}" -ne 0 ]]; then
                        cat "{mock_error}" >&2
                        exit "{apcaccess_exit_code}"
                    fi

                    cat "{mock_output}"
                    """
                )
            )
            mock_apcaccess.chmod(mock_apcaccess.stat().st_mode | stat.S_IEXEC)

            # Keep the developer's own module settings out of the tests.
            env = {key: value for key, value in os.environ.items() if key not in SETTINGS}
            env["PATH"] = f"{temp_dir}:{env['PATH']}"
            if capture_debug_log:
                env["DEBUG_LOG"] = str(debug_log)
            if extra_env:
                env.update(extra_env)

            result = subprocess.run(
                [str(MODULE)],
                cwd=REPO_DIR,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )

            self.assertRegex(result.stderr, rf"\A{expected_stderr}\Z")
            data = json.loads(result.stdout)
            debug_output = debug_log.read_text() if debug_log.exists() else ""

        if capture_debug_log:
            return data, debug_output
        return data

    def assert_error(self, data, *fragments):
        tooltip = data.pop("tooltip")
        self.assertEqual(
            data,
            {"text": "Error", "alt": "alert", "class": "critical", "percentage": 0},
        )
        for fragment in fragments:
            self.assertIn(fragment, tooltip)

    def assert_status(
        self,
        *,
        status_output,
        expected_class,
        expected_alt,
        expected_text,
        tooltip_contains=(),
        extra_env=None,
    ):
        data = self.run_module(apcaccess_output=status_output, extra_env=extra_env)

        self.assertEqual(data["class"], expected_class)
        self.assertEqual(data["alt"], expected_alt)
        self.assertEqual(data["text"], expected_text)

        for fragment in tooltip_contains:
            self.assertIn(fragment, data["tooltip"])

    def test_online(self):
        self.assert_status(
            status_output=build_status_output(status="ONLINE"),
            expected_class="online",
            expected_alt="charging",
            expected_text="100%",
        )

    def test_on_battery_above_warning_threshold(self):
        self.assert_status(
            status_output=build_status_output(status="ONBATT", bcharge="80.0 Percent"),
            expected_class="on-battery",
            expected_alt="discharging",
            expected_text="80%",
        )

    def test_on_battery_above_default_warning_threshold(self):
        self.assert_status(
            status_output=build_status_output(status="ONBATT", bcharge="45.0 Percent"),
            expected_class="on-battery",
            expected_alt="discharging",
            expected_text="45%",
        )

    def test_on_battery_default_warning_threshold(self):
        self.assert_status(
            status_output=build_status_output(status="ONBATT", bcharge="15.0 Percent"),
            expected_class="warning",
            expected_alt="discharging",
            expected_text="15%",
            tooltip_contains=("Battery charge at or below warning threshold",),
        )

    def test_on_battery_missing_charge_does_not_trigger_charge_threshold(self):
        self.assert_status(
            status_output=build_status_output(status="ONBATT", bcharge=""),
            expected_class="on-battery",
            expected_alt="discharging",
            expected_text="Unknown",
            tooltip_contains=("Battery charge unavailable.", "Battery: unavailable"),
        )

    def test_on_battery_invalid_charge_does_not_trigger_charge_threshold(self):
        self.assert_status(
            status_output=build_status_output(status="ONBATT", bcharge="N/A"),
            expected_class="on-battery",
            expected_alt="discharging",
            expected_text="Unknown",
            tooltip_contains=("Battery charge unavailable.", "Battery: N/A"),
        )

    def test_on_battery_charge_above_100_is_clamped_to_full(self):
        self.assert_status(
            status_output=build_status_output(status="ONBATT", bcharge="101.0 Percent"),
            expected_class="on-battery",
            expected_alt="discharging",
            expected_text="100%",
            tooltip_contains=("Battery: 100%",),
        )

    def test_on_battery_negative_charge_is_clamped_to_empty(self):
        self.assert_status(
            status_output=build_status_output(status="ONBATT", bcharge="-1.0 Percent"),
            expected_class="warning",
            expected_alt="discharging",
            expected_text="0%",
            tooltip_contains=("Battery charge at or below warning threshold", "Battery: 0%"),
        )

    def test_on_battery_configurable_warning_threshold(self):
        self.assert_status(
            status_output=build_status_output(status="ONBATT", bcharge="45.0 Percent"),
            expected_class="warning",
            expected_alt="discharging",
            expected_text="45%",
            tooltip_contains=("Battery charge at or below warning threshold",),
            extra_env={"WARNING_CHARGE": "50"},
        )

    def test_on_battery_configurable_critical_threshold(self):
        self.assert_status(
            status_output=build_status_output(status="ONBATT", bcharge="45.0 Percent"),
            expected_class="critical",
            expected_alt="discharging",
            expected_text="45%",
            tooltip_contains=("Battery charge at or below critical threshold",),
            extra_env={"WARNING_CHARGE": "0", "CRITICAL_CHARGE": "50"},
        )

    def test_on_battery_lowbatt_is_shutdown_imminent(self):
        self.assert_status(
            status_output=build_status_output(status="ONBATT LOWBATT", bcharge="15.0 Percent"),
            expected_class="critical",
            expected_alt="discharging",
            expected_text="15%",
            tooltip_contains=("LOW BATTERY - Shutdown imminent",),
        )

    def test_online_lowbatt_is_warning_with_charging_icon(self):
        self.assert_status(
            status_output=build_status_output(status="ONLINE LOWBATT", bcharge="15.0 Percent"),
            expected_class="warning",
            expected_alt="charging",
            expected_text="15%",
            tooltip_contains=("Battery low, currently on mains power",),
        )

    def test_online_overload_keeps_power_icon(self):
        self.assert_status(
            status_output=build_status_output(status="ONLINE OVERLOAD", bcharge="88.0 Percent"),
            expected_class="warning",
            expected_alt="charging",
            expected_text="88%",
            tooltip_contains=("UPS OVERLOADED",),
        )

    def test_online_replacebatt_is_warning(self):
        self.assert_status(
            status_output=build_status_output(status="ONLINE REPLACEBATT", bcharge="88.0 Percent"),
            expected_class="warning",
            expected_alt="charging",
            expected_text="88%",
            tooltip_contains=("REPLACE BATTERY",),
        )

    def test_shutting_down_uses_alert_icon(self):
        self.assert_status(
            status_output=build_status_output(status="SHUTTING DOWN", bcharge="25.0 Percent"),
            expected_class="critical",
            expected_alt="alert",
            expected_text="Alert",
            tooltip_contains=("SHUTTING DOWN",),
        )

    def test_commlost_uses_unknown_icon(self):
        self.assert_status(
            status_output=build_status_output(status="COMMLOST", bcharge="0.0 Percent"),
            expected_class="warning",
            expected_alt="unknown",
            expected_text="Unknown",
            tooltip_contains=("COMMUNICATION LOST",),
        )

    def test_online_commlost_prefers_unknown_icon(self):
        self.assert_status(
            status_output=build_status_output(status="ONLINE COMMLOST", bcharge="54.0 Percent"),
            expected_class="warning",
            expected_alt="unknown",
            expected_text="Unknown",
            tooltip_contains=("COMMUNICATION LOST",),
        )

    def test_no_battery_is_critical_alert(self):
        self.assert_status(
            status_output=build_status_output(status="NOBATT", bcharge="0.0 Percent"),
            expected_class="critical",
            expected_alt="alert",
            expected_text="Alert",
            tooltip_contains=("NO BATTERY DETECTED",),
        )

    def test_lowbatt_without_power_context_is_critical_alert(self):
        self.assert_status(
            status_output=build_status_output(status="LOWBATT", bcharge="4.0 Percent"),
            expected_class="critical",
            expected_alt="alert",
            expected_text="Alert",
            tooltip_contains=("LOW BATTERY - Power state unknown",),
        )

    def test_unknown_status_is_reported(self):
        self.assert_status(
            status_output=build_status_output(status="MYSTERY", bcharge="66.0 Percent"),
            expected_class="warning",
            expected_alt="unknown",
            expected_text="Unknown",
            tooltip_contains=("Unknown status flag(s): MYSTERY",),
        )

    def test_blank_status_field_is_reported_as_unknown_status(self):
        self.assert_status(
            status_output=build_status_output(status="", bcharge="66.0 Percent"),
            expected_class="warning",
            expected_alt="unknown",
            expected_text="Unknown",
            tooltip_contains=("Unknown status: (empty)", "Status: "),
        )

    def test_missing_status_field_returns_critical_payload(self):
        data = self.run_module(apcaccess_output=build_status_output(status=None))

        self.assert_error(data, "missing STATUS field")

    def test_status_text_with_json_metacharacters_is_escaped(self):
        status = 'MYSTERY"FLAG\\PATH'

        self.assert_status(
            status_output=build_status_output(status=status, bcharge="66.0 Percent"),
            expected_class="warning",
            expected_alt="unknown",
            expected_text="Unknown",
            tooltip_contains=(f"Unknown status flag(s): {status}", f"Status: {status}"),
        )

    def test_status_text_with_literal_unicode_escape_sequence_is_escaped(self):
        status = r"MYSTERY\u26A0"

        self.assert_status(
            status_output=build_status_output(status=status, bcharge="66.0 Percent"),
            expected_class="warning",
            expected_alt="unknown",
            expected_text="Unknown",
            tooltip_contains=(f"Unknown status flag(s): {status}", f"Status: {status}"),
        )

    def test_status_text_with_multibyte_unicode_is_preserved(self):
        status = "MYSTERY⚠é😀"

        self.assert_status(
            status_output=build_status_output(status=status, bcharge="66.0 Percent"),
            expected_class="warning",
            expected_alt="unknown",
            expected_text="Unknown",
            tooltip_contains=(f"Unknown status flag(s): {status}", f"Status: {status}"),
        )

    def test_status_text_with_control_character_uses_unicode_escape(self):
        status = "MYSTERY\x1fFLAG"

        self.assert_status(
            status_output=build_status_output(status=status, bcharge="66.0 Percent"),
            expected_class="warning",
            expected_alt="unknown",
            expected_text="Unknown",
            tooltip_contains=(f"Unknown status flag(s): {status}", f"Status: {status}"),
        )

    def test_field_values_may_contain_colons(self):
        self.assert_status(
            status_output=build_status_output(status="VENDOR:FLAG", bcharge="66.0 Percent"),
            expected_class="warning",
            expected_alt="unknown",
            expected_text="Unknown",
            tooltip_contains=("Unknown status flag(s): VENDOR:FLAG", "Status: VENDOR:FLAG"),
        )

    def test_status_whitespace_and_padded_charge_are_normalized(self):
        self.assert_status(
            status_output=build_status_output(
                status="  ONLINE   LOWBATT  ",
                bcharge="095.0 Percent",
            ),
            expected_class="warning",
            expected_alt="charging",
            expected_text="95%",
            tooltip_contains=("Battery low, currently on mains power",),
        )

    def test_info_flags_are_listed_in_tooltip(self):
        self.assert_status(
            status_output=build_status_output(status="ONLINE BOOST CAL SLAVEDOWN", bcharge="90.0 Percent"),
            expected_class="online",
            expected_alt="charging",
            expected_text="90%",
            tooltip_contains=(
                "Voltage boost active.",
                "Calibration in progress.",
                "Slave not responding.",
            ),
        )

    def test_slave_reports_one_message(self):
        for status, expected, unexpected in (
            ("ONLINE SLAVE", "Running as slave.", "Slave not responding."),
            ("ONLINE SLAVE SLAVEDOWN", "Slave not responding.", "Running as slave."),
        ):
            with self.subTest(status=status):
                data = self.run_module(apcaccess_output=build_status_output(status=status))
                self.assertEqual(data["class"], "online")
                self.assertIn(expected, data["tooltip"])
                self.assertNotIn(unexpected, data["tooltip"])

    def test_apcaccess_failure_returns_critical_payload(self):
        data = self.run_module(
            apcaccess_exit_code=1,
            apcaccess_stderr="Error contacting apcupsd @ localhost:3551: Connection refused\n",
        )

        self.assert_error(data, "UPS: Cannot query apcupsd", "Error contacting apcupsd")

    def test_empty_apcaccess_output_returns_critical_payload(self):
        data = self.run_module(apcaccess_output="")

        self.assertEqual(
            data,
            {
                "text": "Error",
                "alt": "alert",
                "tooltip": "UPS: apcaccess returned no status data",
                "class": "critical",
                "percentage": 0,
            },
        )

    def test_non_numeric_charge_threshold_config_returns_error_payload(self):
        data = self.run_module(
            apcaccess_output=build_status_output(status="ONLINE"),
            extra_env={"WARNING_CHARGE": "soon"},
        )

        self.assert_error(data, "Invalid charge threshold config")

    def test_out_of_range_charge_threshold_config_returns_error_payload(self):
        data = self.run_module(
            apcaccess_output=build_status_output(status="ONLINE"),
            extra_env={"WARNING_CHARGE": "101"},
        )

        self.assert_error(data, "integers from 0 to 100")

    def test_overlapping_charge_threshold_config_returns_error_payload(self):
        data = self.run_module(
            apcaccess_output=build_status_output(status="ONLINE"),
            extra_env={"WARNING_CHARGE": "20", "CRITICAL_CHARGE": "20"},
        )

        self.assert_error(data, "CRITICAL_CHARGE must be lower than WARNING_CHARGE")

    def test_unknown_status_debug_level_two_logs_once(self):
        _, debug_output = self.run_module(
            apcaccess_output=build_status_output(status="MYSTERY", bcharge="66.0 Percent"),
            extra_env={"DEBUG": "2"},
            capture_debug_log=True,
        )

        self.assertEqual(debug_output.count("=== "), 1)

    def test_debug_level_one_logs_only_unknown_statuses(self):
        for status, expected_entries in (("ONLINE", 0), ("MYSTERY", 1), ("", 1)):
            with self.subTest(status=status):
                _, debug_output = self.run_module(
                    apcaccess_output=build_status_output(status=status),
                    extra_env={"DEBUG": "1"},
                    capture_debug_log=True,
                )
                self.assertEqual(debug_output.count("=== "), expected_entries)

    def test_debug_level_two_logs_failed_queries(self):
        data, debug_output = self.run_module(
            apcaccess_exit_code=1,
            apcaccess_stderr="Connection refused\n",
            extra_env={"DEBUG": "2"},
            capture_debug_log=True,
        )

        self.assert_error(data, "Connection refused")
        self.assertIn("Connection refused", debug_output)

    def test_unwritable_debug_log_does_not_break_the_module(self):
        data = self.run_module(
            apcaccess_output=build_status_output(status="MYSTERY"),
            extra_env={"DEBUG": "1", "DEBUG_LOG": "/nonexistent/debug.log"},
            expected_stderr=r".*/nonexistent/debug\.log: .*\n",
        )

        self.assertEqual(data["class"], "warning")

    def test_full_report_produces_the_documented_payload(self):
        self.assertEqual(
            self.run_module(apcaccess_output=FULL_REPORT),
            {
                "text": "100%",
                "alt": "charging",
                "tooltip": (
                    "⚠ REPLACE BATTERY\n"
                    "Status: ONLINE REPLACEBATT\n"
                    "Battery: 100%\n"
                    "Load: 73.0%\n"
                    "Runtime: 5.3 min\n"
                    "Line: 229.0 V"
                ),
                "class": "warning",
                "percentage": 100,
            },
        )

    def test_readings_the_ups_does_not_report_are_left_out(self):
        data = self.run_module(
            apcaccess_output=build_status_output(loadpct=None, timeleft=None, linev=None),
        )

        self.assertEqual(data["tooltip"], "Status: ONLINE\nBattery: 100%")

    def test_thresholds_are_inclusive(self):
        env = {"WARNING_CHARGE": "030", "CRITICAL_CHARGE": "08"}
        for charge, expected_class in (
            ("31.0", "on-battery"),
            ("30.0", "warning"),
            ("9.0", "warning"),
            ("8.0", "critical"),
        ):
            with self.subTest(charge=charge):
                data = self.run_module(
                    apcaccess_output=build_status_output(
                        status="ONBATT", bcharge=f"{charge} Percent"
                    ),
                    extra_env=env,
                )
                self.assertEqual(data["class"], expected_class)
                self.assertEqual(data["percentage"], int(float(charge)))

    def test_disabled_thresholds_never_change_the_class(self):
        data = self.run_module(
            apcaccess_output=build_status_output(status="ONBATT", bcharge="0.0 Percent"),
            extra_env={"WARNING_CHARGE": "0", "CRITICAL_CHARGE": "0"},
        )

        self.assertEqual(data["class"], "on-battery")

    def test_thresholds_do_not_apply_on_mains_power(self):
        data = self.run_module(
            apcaccess_output=build_status_output(status="ONLINE", bcharge="1.0 Percent"),
        )

        self.assertEqual(data["class"], "online")

    def test_problem_without_power_state_uses_alert_icon(self):
        for status in ("REPLACEBATT", "OVERLOAD"):
            with self.subTest(status=status):
                self.assert_status(
                    status_output=build_status_output(status=status),
                    expected_class="warning",
                    expected_alt="alert",
                    expected_text="Alert",
                )

    def test_warning_does_not_downgrade_critical(self):
        self.assert_status(
            status_output=build_status_output(status="ONBATT OVERLOAD LOWBATT REPLACEBATT"),
            expected_class="critical",
            expected_alt="discharging",
            expected_text="100%",
            tooltip_contains=("UPS OVERLOADED", "REPLACE BATTERY", "LOW BATTERY"),
        )

    def test_status_with_glob_characters_is_not_expanded(self):
        self.assert_status(
            status_output=build_status_output(status="ONLINE *"),
            expected_class="warning",
            expected_alt="charging",
            expected_text="100%",
            tooltip_contains=("Unknown status flag(s): *\n",),
        )


if __name__ == "__main__":
    unittest.main()
