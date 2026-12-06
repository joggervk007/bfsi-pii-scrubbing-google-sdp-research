import random
import unittest

from bfsi_google_sdp.validators import VERHOEFF_D, VERHOEFF_P, verhoeff_checksum


class VerhoeffTests(unittest.TestCase):
    def test_multiplication_table_matches_dihedral_group(self):
        for left in range(10):
            self.assertEqual(len(VERHOEFF_D[left]), 10)
            for right in range(10):
                if left < 5:
                    expected = (left + right) % 5 + (5 if right >= 5 else 0)
                else:
                    expected = (left - right) % 5 + (5 if right < 5 else 0)
                self.assertEqual(VERHOEFF_D[left][right], expected)

    def test_known_vector(self):
        self.assertEqual(verhoeff_checksum("236"), "3")

    def test_generated_numbers_validate(self):
        rng = random.Random(42)
        for _ in range(1000):
            prefix = str(rng.randint(2, 9)) + "".join(str(rng.randrange(10)) for _ in range(10))
            number = prefix + verhoeff_checksum(prefix)
            state = 0
            for position, digit in enumerate(reversed(number)):
                state = VERHOEFF_D[state][VERHOEFF_P[position % 8][int(digit)]]
            self.assertEqual(state, 0)


if __name__ == "__main__":
    unittest.main()
