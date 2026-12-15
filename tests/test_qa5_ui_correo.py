from pathlib import Path


def test_confirm_button_blocks_double_click_until_result():
    html = (Path(__file__).resolve().parents[1] / "correo_asistido.html").read_text(encoding="utf-8")

    assert "if (confirmando) return;" in html
    assert "el.btnFinalConfirm.disabled = true;" in html
    assert "finalizarConfirmacion();" in html


def test_confirmation_key_is_reused_until_response_then_reset():
    html = (Path(__file__).resolve().parents[1] / "correo_asistido.html").read_text(encoding="utf-8")

    assert "let claveIdempotenciaConfirmacion = null;" in html
    assert "if (!claveIdempotenciaConfirmacion) claveIdempotenciaConfirmacion = crypto.randomUUID();" in html
    assert "clave_idempotencia: claveIdempotenciaConfirmacion" in html
    assert "claveIdempotenciaConfirmacion = null;" in html


def test_uncertain_queue_state_is_rendered_for_manual_review():
    html = (Path(__file__).resolve().parents[1] / "correo_asistido.html").read_text(encoding="utf-8")

    assert "revision:" in html
    assert "Revisión necesaria" in html
