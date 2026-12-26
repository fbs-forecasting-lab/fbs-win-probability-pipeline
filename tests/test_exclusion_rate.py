"""Exclusion rate: already-played games are reported on their own and never count as exclusions."""

import unittest
from unittest.mock import patch

from src.pipeline import monitoring_metrics as metrics
from src.pipeline.monitor_contract import POLICY

CUTOFF = '2026-12-24T18:52:00Z'
BEFORE, AFTER = '2026-12-23T17:00:00+00:00', '2027-01-02T01:00:00+00:00'


def rejected(*reasons, kickoff=AFTER):
    return {'reasons': list(reasons), 'cutoff': kickoff}


class ExclusionRateTests(unittest.TestCase):
    def measure(self, games, eligible=0, excluded=0, quarantined=0, cutoff=CUTOFF):
        retained = eligible + len(games)
        rows = [{'prior_win_pct_diff': 0, 'prior_avg_margin_diff': 0, 'home_field': 0}] * eligible
        predictions = [{'game_id': str(n), 'home_win_probability': .5, 'away_win_probability': .5} for n in range(eligible)]
        counts = {'input': retained + excluded + quarantined, 'retained': retained, 'excluded': excluded, 'quarantined': quarantined}
        return metrics.quality({'counts': counts}, {'eligible': eligible, 'rejected': games, 'forecast_cutoff': cutoff},
                               rows, predictions, '2026-12-24T18:10:00Z', '2026-12-24T18:55:00Z')

    def codes(self, report):
        return {issue['code'] for issue in report['issues']}

    def test_december_24_is_one_of_twenty_six(self):
        games = [rejected('prediction_target_completed', kickoff=BEFORE)] * 18 + [rejected('missing_home_history')]
        report = self.measure(games, eligible=25)
        self.assertEqual(report['counts']['input'], 44)
        self.assertEqual(report['rates']['exclusion_rate'], 1/26)
        self.assertEqual((report['already_played'], report['feature_rejected'], report['eligible']), (18, 19, 25))
        self.assertEqual(report['reasons'], {'prediction_target_completed': 18, 'missing_home_history': 1})
        self.assertNotIn('exclusion_rate', self.codes(report))
        self.assertEqual(report['rates']['missing_history_rate'], 1/44)  # the other rates keep their denominators
        self.assertEqual(report['rates']['quarantine_rate'], 0)

    def test_no_games_left_gives_no_rate_and_no_issue(self):
        for games in ([], [rejected('prediction_target_completed', kickoff=BEFORE)] * 3):
            with self.subTest(games=len(games)):
                report = self.measure(games)
                self.assertIsNone(report['rates']['exclusion_rate'])
                self.assertEqual(report['already_played'], len(games))
                self.assertNotIn('exclusion_rate', self.codes(report))

    def test_stored_kickoff_against_the_cutoff_decides_a_started_game(self):
        for kickoff, played in (('2026-12-24T18:51:59+00:00', 1), ('2026-12-24T18:52:00+00:00', 1),
                                ('2026-12-24T13:52:00-05:00', 1), ('2026-12-24T18:52:01+00:00', 0)):
            with self.subTest(kickoff=kickoff):
                report = self.measure([rejected('scheduled_start_not_after_cutoff', kickoff=kickoff)], eligible=1)
                self.assertEqual(report['already_played'], played)
                self.assertEqual(report['rates']['exclusion_rate'], 0 if played else .5)

    def test_every_other_reason_still_counts(self):
        for reason in ('missing_home_history', 'missing_away_history', 'home_history_not_before_cutoff',
                       'away_history_not_before_forecast_cutoff', 'schedule_observed_at_or_after_cutoff',
                       'stale_schedule_observation', 'previous_schedule_started_before_cutoff', 'revised_matchup_identity'):
            with self.subTest(reason=reason):
                report = self.measure([rejected(reason)], eligible=3)
                self.assertEqual((report['already_played'], report['rates']['exclusion_rate']), (0, .25))
                self.assertIn('exclusion_rate', self.codes(report))

    def test_missing_evidence_is_never_read_as_already_played(self):
        cases = (([rejected('kickoff_tbd', 'scheduled_start_not_after_cutoff', kickoff=BEFORE)], CUTOFF),
                 ([rejected('missing_home_history', kickoff=None)], CUTOFF),
                 ([{'reasons': ['missing_home_history']}], CUTOFF),
                 ([rejected('missing_home_history', kickoff=BEFORE)], None))
        for games, cutoff in cases:
            with self.subTest(games=games, cutoff=cutoff):
                self.assertEqual(self.measure(games, eligible=1, cutoff=cutoff)['rates']['exclusion_rate'], .5)

    def test_an_already_played_game_with_a_second_reason_is_left_out(self):
        games = [rejected('missing_home_history', kickoff=BEFORE), rejected('prediction_target_completed', 'missing_away_history')]
        report = self.measure(games, eligible=2)
        self.assertEqual((report['already_played'], report['rates']['exclusion_rate']), (2, 0))
        self.assertEqual(report['rates']['missing_history_rate'], .5)

    def test_normalization_exclusions_count_and_the_limit_is_unchanged(self):
        played = [rejected('completed', kickoff=BEFORE)] * 5
        self.assertEqual(POLICY['exclusion_rate'], 0.20)
        self.assertEqual(POLICY['version'], 'monitor-policy-v1')
        at_limit = self.measure(played, eligible=4, excluded=1)
        self.assertEqual(at_limit['rates']['exclusion_rate'], .2)
        self.assertNotIn('exclusion_rate', self.codes(at_limit))
        self.assertIn('exclusion_rate', self.codes(self.measure(played, eligible=3, excluded=1)))

    def test_the_clock_is_not_used(self):
        with patch.object(metrics, 'datetime', wraps=metrics.datetime) as clock:
            self.measure([rejected('scheduled_start_not_after_cutoff', kickoff=BEFORE)], eligible=1)
        self.assertEqual({call[0] for call in clock.method_calls}, {'fromisoformat'})

    def test_accounting_checks_are_unchanged(self):
        with self.assertRaises(metrics.ContractError):
            metrics.quality({'counts': {'input': 3, 'retained': 1, 'excluded': 0, 'quarantined': 0}},
                            {'eligible': 0, 'rejected': [rejected('completed')]}, [], [], CUTOFF, CUTOFF)
        with self.assertRaises(metrics.ContractError):
            metrics.quality({'counts': {'input': 2, 'retained': 2, 'excluded': 0, 'quarantined': 0}},
                            {'eligible': 0, 'rejected': [rejected('completed')]}, [], [], CUTOFF, CUTOFF)


if __name__ == '__main__':
    unittest.main()
