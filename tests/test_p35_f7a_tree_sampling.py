"""Real process-tree measurement without a database or model invocation."""
import os
import subprocess
import sys
import time

import pytest

pytestmark=pytest.mark.skipif(sys.platform!="linux",reason="Linux procfs")
pytest.importorskip("psycopg")
from test_p35_f7_live_deployment import process_tree,start_time,process_rss


def test_process_tree_counts_real_owned_child_without_signalling_foreign_process():
    parent=os.getpid()
    identity=start_time(parent)
    before,_=process_tree(parent,identity)
    child=subprocess.Popen([sys.executable,"-c","import time; data=bytearray(8*1024*1024); time.sleep(20)"],
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        # Child may not have loaded its interpreter yet; wait for its RSS.
        deadline=time.monotonic()+3
        while process_rss(child.pid)<8192 and time.monotonic()<deadline:
            time.sleep(.05)
        child_rss=process_rss(child.pid)
        rss,count=process_tree(parent,identity)
        assert count>=2 and rss>=child_rss
        # The pytest parent may allocate or release memory while sampling.
        # Avoid asserting an exact sum from two different instants.
        assert rss>=before+4096
        with pytest.raises(ValueError):
            process_tree(parent,"not-this-start-time")
    finally:
        child.terminate()
        child.wait(timeout=5)
