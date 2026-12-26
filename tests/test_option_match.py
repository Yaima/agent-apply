"""match_option: a stored answer selects the one option that states it, or nothing."""
import unittest
from agent.forms.match import match_accept, match_decline, match_option


def pick(value, *options):
    i = match_option(value, options)
    return None if i is None else options[i]


class TestMatchOption(unittest.TestCase):
    def test_male_is_not_female(self):
        self.assertEqual(pick("Male", "Female", "Male"), "Male")
        self.assertEqual(pick("Male", "Woman", "Man"), "Man")
        self.assertIsNone(pick("Male", "Female", "Non-binary"))

    def test_no_only_matches_a_no(self):
        self.assertEqual(pick("No", "Not sure / unknown", "Yes", "No"), "No")
        self.assertEqual(pick("No", "Yes, I have a disability", "No, I do not have a disability"),
                         "No, I do not have a disability")
        self.assertIsNone(pick("No", "Not sure", "None of the above", "Yes"))

    def test_ambiguous_yes_is_left_alone(self):
        self.assertIsNone(pick("Yes", "Yes, as a citizen", "Yes, on a visa", "No"))

    def test_absent_answer_is_left_alone(self):
        self.assertIsNone(pick("Asian", "Black or African American", "White"))

    def test_negation_must_agree(self):
        vet = ("I identify as one or more of the classifications of protected veteran",
               "I am not a protected veteran", "I don't wish to answer")
        self.assertEqual(pick("not a veteran", *vet), vet[1])
        self.assertEqual(pick("Hispanic", "Not Hispanic or Latino", "Hispanic or Latino"), "Hispanic or Latino")
        self.assertIsNone(pick("Hispanic", "Not Hispanic or Latino"))

    def test_parenthetical_aside_does_not_block_a_match(self):
        self.assertEqual(pick("White", "Hispanic or Latino", "White (Not Hispanic or Latino)",
                              "Asian (Not Hispanic or Latino)"), "White (Not Hispanic or Latino)")

    def test_country(self):
        self.assertEqual(pick("United States", "United States Minor Outlying Islands", "United States of America"),
                         "United States of America")
        self.assertEqual(pick("United States", "United Kingdom +44", "United States +1"), "United States +1")

    def test_place_needs_the_same_city_and_state(self):
        self.assertEqual(pick("Portland, OR, United States", "Portland, Maine, United States",
                              "Portland, Oregon, United States"), "Portland, Oregon, United States")
        self.assertIsNone(pick("Portland, OR, United States", "Portland, Maine, United States"))
        self.assertIsNone(pick("San Francisco, CA", "South San Francisco, California, United States"))

    def test_numbers_must_be_exact(self):
        self.assertIsNone(pick("$150,000", "$100,000 - $150,000", "$200,000+"))


class TestConsentAndDecline(unittest.TestCase):
    def test_having_no_disability_is_not_declining(self):
        opts = ["Yes, I have a disability", "No, I don't have a disability", "I don’t wish to answer"]
        self.assertEqual(match_decline(opts), 2)
        self.assertIsNone(match_decline(opts[:2]))

    def test_cc305_decline_wording(self):
        self.assertEqual(match_decline(["No, I do not have a disability", "I do not want to answer"]), 1)

    def test_accept_never_picks_a_refusal(self):
        self.assertEqual(match_accept(["I do not agree", "I disagree", "I agree"]), 2)
        self.assertIsNone(match_accept(["I do not consent"]))


if __name__ == "__main__":
    unittest.main()
