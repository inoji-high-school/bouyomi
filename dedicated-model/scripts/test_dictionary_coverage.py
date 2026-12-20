import unittest
from unittest.mock import patch

from dictionary_coverage import matches
from lexicon import default_dictionary, registered
from prepare import reading


class DictionaryCoverage(unittest.TestCase):
    def setUp(self):
        # These exact strings are the committed Layer 1 baseline and must
        # also be reproducible when a local corpus dictionary is installed.
        from pronunciation import use_layer0
        self.enterContext(use_layer0.set(False))

    def test_longest_repeated_and_protected_terms(self):
        self.assertEqual(list(matches('永田栞里、永田栞。absとabs。[abs] myabs https://t.co/abs')),
                         [('永田栞里', 0, 4), ('永田栞', 5, 8), ('abs', 9, 12), ('abs', 13, 16)])
        self.assertEqual(registered('キレキレの動きとキレキレ係'), 'キレキレの動きとケレケレガカリ')

    def test_comparison_only_and_ambiguous_case(self):
        self.assertEqual(registered('SNSとiPhone'), 'SNSとiPhone')
        self.assertEqual(reading('SNSとiPhone'), reading('snsとiphone'))
        self.assertEqual(registered('[SNS] mySNS https://t.co/SNS', comparison=True),
                         '[SNS] mySNS https://t.co/SNS')
        with patch('lexicon.default_dictionary') as mocked:
            mocked.return_value.pattern = default_dictionary().pattern
            mocked.return_value.entries = {'foo': 'フー', 'FOO': 'エフオーオー'}
            self.assertEqual(registered('Foo', comparison=True), 'Foo')
