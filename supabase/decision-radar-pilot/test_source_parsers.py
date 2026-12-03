import json
import unittest
from source_parsers import parse_treasury_xml, parse_bls_json

class ParserTests(unittest.TestCase):
    def test_treasury(self):
        xml=b'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:d="urn:d" xmlns:m="urn:m"><entry><content><m:properties><d:NEW_DATE>2025-01-03T00:00:00</d:NEW_DATE><d:BC_3MONTH>4.25</d:BC_3MONTH><d:BC_10YEAR>4.5</d:BC_10YEAR></m:properties></content></entry></feed>'
        r=parse_treasury_xml(xml,"202501","nominal","2025-01-04T00:00:00Z",{"BC_3MONTH"})
        self.assertEqual(len(r),1)
        self.assertEqual(r[0]["metric_code"],"UST_3M")
        self.assertIsNone(r[0]["published_at"])
        self.assertEqual(r[0]["quality"],"UNVERIFIED")
        with self.assertRaises(ValueError):
            parse_treasury_xml(xml,"202501","nominal","2025-01-04T00:00:00Z",{"TC_10YEAR"})
        with self.assertRaises(ValueError):
            parse_treasury_xml(xml,"202501","nominal","2025-01-02T00:00:00Z",{"BC_3MONTH"})

    def test_bls(self):
        payload=json.dumps({"status":"REQUEST_SUCCEEDED","Results":{"series":[{"seriesID":"LNS14000000","data":[{"year":"2025","period":"M02","value":"4.0"},{"year":"2025","period":"M13","value":"4.1"}]}]}}).encode()
        r=parse_bls_json(payload,"2025-03-10T00:00:00Z",{"LNS14000000"})
        self.assertEqual(len(r),1)
        self.assertEqual(r[0]["period_end"],"2025-02-28")
        self.assertIsNone(r[0]["release_id"])
        self.assertEqual(r[0]["revision_status"],"REQUIRES_CANONICAL_DEDUP")
        with self.assertRaises(ValueError):
            parse_bls_json(payload,"2025-02-10T00:00:00Z",{"LNS14000000"})

if __name__=="__main__":
    unittest.main()
