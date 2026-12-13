from PIL import Image, ImageDraw

from adpipe.tts import speech_text
from adpipe.visuals import MixedFont

FONT = "assets/fonts/Poppins-Bold.ttf"


def test_currency_and_percent_are_spoken():
    assert speech_text("₱2,000 lang") == "2,000 pesos lang"
    assert speech_text("Only $9.99") == "Only 9.99 dollars"
    assert speech_text("Save 20 % now") == "Save 20 percent now"


def test_emoji_dropped_and_punctuation_tidy():
    assert speech_text("Café 😊 ready? Yes — tara na…") == "Café ready? Yes, tara na."
    assert speech_text("salt & pepper") == "salt and pepper"


def test_peso_sign_uses_fallback_font():
    f = MixedFont(FONT, 60)
    fonts = [font for font, _ in f.runs("₱2,000")]
    assert fonts[0] is f.fallback and fonts[-1] is f.primary


def test_fallback_glyph_is_not_a_box():
    """The peso sign must draw differently from a character no font has."""
    f = MixedFont(FONT, 80)

    def render(ch):
        im = Image.new("L", (120, 120))
        f.draw(ImageDraw.Draw(im), (10, 10), ch, 255)
        return im.tobytes()

    assert render("₱") != render("\U000F0000")  # private-use char -> .notdef box
