"""Extra (not in the plan's 44): instrument-master parsing, from the XTS docs example."""
from datetime import date

from scalper.broker.xts import parse_master
from scalper.models import OptionType

DOC_LINE = ("NSEFO|48225|2|NIFTY|NIFTY2621725700PE|OPTIDX|NIFTY-OPTIDX|2604800048225|588|114.5|"
            "1801|0.05|65|1|-1|Nifty 50|2026-02-17T14:30:00|25700|4|NIFTY 17FEB2026 PE 25700|1|1|"
            "NIFTY2621725700PE")
OLD_LAYOUT = ("NSEFO|48226|2|NIFTY|NIFTY2621725700CE|OPTIDX|NIFTY-OPTIDX|2604800048226|588|114.5|"
              "1801|0.05|65|-1|Nifty 50|2026-02-17T14:30:00|25700|3")
OTHERS = ("NSEFO|1|1|NIFTY|NIFTY26JANFUT|FUTIDX|x|y|1|1|1|0.05|65|1|-1|Nifty 50|2026-01-27T14:30:00\n"
          "NSEFO|2|2|BANKNIFTY|BN|OPTIDX|x|y|1|1|1|0.05|30|1|-1|Nifty Bank|2026-02-17T14:30:00|50000|3")


def test_parse_master_reads_doc_layout_and_lot_size():
    [ins] = parse_master(DOC_LINE)
    assert (ins.instrument_id, ins.strike, ins.option_type, ins.expiry, ins.lot_size) == \
        (48225, 25700, OptionType.PE, date(2026, 2, 17), 65)


def test_parse_master_accepts_layout_without_multiplier_and_skips_others():
    got = parse_master("\n".join([OLD_LAYOUT, OTHERS]))
    assert [(i.instrument_id, i.option_type) for i in got] == [(48226, OptionType.CE)]
