import configparser
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from hqbuddy.hqip_gen import gen_default_hqip


class DefaultHqipTest(unittest.TestCase):
    def test_defaults_follow_device_and_dependent_enum(self):
        meta_xml = '''\
<root>
  <cfg_group name="MEMORY">
    <cfg name="PACKAGE_TYPE">
      <values type="enum" default="1">
        <cond>ip_device startswith 'SK7Z-80-D1-8U100'</cond>
        <value>1</value>
      </values>
      <values type="enum" default="0">
        <cond>not (ip_device startswith 'SK7Z-80-D1-8U100')</cond>
        <value>0</value>
      </values>
    </cfg>
    <cfg name="IO_WIDTH">
      <values type="enum" default="8">
        <cond>MEMORY.PACKAGE_TYPE == '0'</cond>
        <value>8</value>
        <value>16</value>
      </values>
      <values type="enum" default="16">
        <active_cond>MEMORY.PACKAGE_TYPE == '1'</active_cond>
        <value>16</value>
      </values>
    </cfg>
    <cfg name="LINK_WIDTH">
      <values type="enum" default="MEMORY.IO_WIDTH">
        <value>8</value>
        <value>16</value>
      </values>
    </cfg>
  </cfg_group>
</root>
'''
        with TemporaryDirectory() as directory:
            meta = Path(directory) / "controller.xml"
            meta.write_text(meta_xml, encoding="utf-8")
            hqip = Path(directory) / "controller.hqip"
            for device, package, width in (
                ("sk7z-80-d1-8u100ci", "1", "16"),
                ("SK7Z-80-D0TS-8U256CI", "0", "8"),
            ):
                with self.subTest(device=device):
                    gen_default_hqip(meta, hqip, device)
                    config = configparser.ConfigParser()
                    config.read(hqip, encoding="utf-8")
                    self.assertEqual(config["General"]["MEMORY.PACKAGE_TYPE"], package)
                    self.assertEqual(config["General"]["MEMORY.IO_WIDTH"], width)
                    self.assertEqual(config["General"]["MEMORY.LINK_WIDTH"], width)
