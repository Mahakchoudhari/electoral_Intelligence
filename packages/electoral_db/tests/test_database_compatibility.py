import unittest
from electoral_db.database_compatibility import project_application_sql


class DatabaseCompatibilityTests(unittest.TestCase):
    def test_fixed_analytics_use_relational_votes_and_state_join(self):
        query, needs = project_application_sql(
            'SELECT sum(br.votes_bjp), d.state_name FROM booth_results br JOIN districts d ON true',
            party_mode='nf',
        )
        self.assertTrue(needs)
        self.assertIn('FROM public.booth_votes bv', query)
        self.assertIn('FROM _nf_results br', query)
        self.assertIn('JOIN _nf_districts d', query)
        self.assertIn('LEFT JOIN public.states', query)
        self.assertNotIn('INSERT', query)

    def test_legacy_party_mode_keeps_native_votes_columns(self):
        query, needs = project_application_sql(
            'SELECT sum(br.votes_bjp), d.state_name FROM booth_results br JOIN districts d ON true',
            party_mode='legacy',
        )
        self.assertTrue(needs)
        self.assertIn('FROM booth_results br', query)
        self.assertNotIn('_nf_results', query)
        self.assertNotIn('FROM public.booth_votes bv', query)
        self.assertIn('JOIN _nf_districts d', query)
        self.assertIn("to_jsonb(d)->>'state_name'", query)
        self.assertNotIn('SELECT d.*, s.state_name', query)

    def test_existing_cte_binds_and_boundary_aliases_are_preserved(self):
        query, needs = project_application_sql(
            'WITH chosen AS (SELECT $1::bigint AS id) SELECT vb.vil_lgd, vb.district_code '
            'FROM public.village_boundaries vb JOIN chosen c ON c.id=vb.objectid'
        )
        self.assertFalse(needs)
        self.assertEqual(query.count('WITH '), 1)
        self.assertIn('$1::bigint', query)
        self.assertIn('vb.v_lgd AS vil_lgd', query)
        self.assertIn('a.district_code', query)

    def test_nonlegacy_and_write_queries_are_untouched(self):
        for sql in ['SELECT * FROM public.booth_votes', 'UPDATE districts SET name=$1']:
            self.assertEqual(project_application_sql(sql), (sql, False))
