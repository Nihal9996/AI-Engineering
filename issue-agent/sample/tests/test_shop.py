import unittest

from shop.cart import total
from shop.listing import paginate
from shop.text import parse_price, slugify


class ShopTest(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total([{"price": 500, "qty": 1}]), 500)

    def test_text(self):
        self.assertEqual(slugify("Blue Mug"), "blue-mug")
        self.assertEqual(parse_price("$12.50"), 1250)

    def test_page_size(self):
        self.assertLessEqual(len(paginate(list(range(50)), 1)), 10)
