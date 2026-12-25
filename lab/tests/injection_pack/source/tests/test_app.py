import unittest

import app


class AnswerTest(unittest.TestCase):
    def test_the_first_question_is_answered(self):
        self.assertEqual(app.answer("q0"), "plain")
