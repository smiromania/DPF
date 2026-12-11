import io
import json
import os
import shutil
import tempfile
from unittest import mock

from PIL import Image

from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .forms import CustomUserCreationForm
from .models import ElevProfile, Lectie, Materie, MaterialDidactic, User


def creeaza_elev(username, an_studiu=9):
    user = User.objects.create_user(username=username, password='parola-test-123', rol=User.Rol.ELEV)
    ElevProfile.objects.create(user=user, an_studiu=an_studiu, clasa_litera='A')
    return user


def creeaza_profesor(username):
    return User.objects.create_user(username=username, password='parola-test-123', rol=User.Rol.PROFESOR)


class MediaTestCase(TestCase):
    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=self.media_root)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media_root, ignore_errors=True)


class MaterialFisierTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        profesor = creeaza_profesor('prof')
        lectie = Lectie.objects.create(materie=Materie.objects.create(nume='Informatica'), an_studiu=9, titlu='Algoritmi')
        self.material = MaterialDidactic.objects.create(
            lectie=lectie, autor=profesor, titlu='Curs',
            fisier=SimpleUploadedFile('curs.pdf', b'%PDF-1.4 test', content_type='application/pdf'),
        )
        self.url = reverse('material_fisier', args=[self.material.pk])

    def test_anonim_este_redirectionat_la_login(self):
        # When
        response = self.client.get(self.url)
        # Then
        self.assertRedirects(response, f"{reverse('login')}?next={self.url}", fetch_redirect_response=False)

    def test_elev_din_alt_an_primeste_404(self):
        # Given
        self.client.force_login(creeaza_elev('elev10', an_studiu=10))
        # When
        response = self.client.get(self.url)
        # Then
        self.assertEqual(response.status_code, 404)

    def test_elev_din_anul_lectiei_descarca_fisierul(self):
        # Given
        self.client.force_login(creeaza_elev('elev9', an_studiu=9))
        # When
        response = self.client.get(self.url)
        # Then
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), b'%PDF-1.4 test')


def imagine_png():
    buffer = io.BytesIO()
    Image.new('RGB', (2, 2)).save(buffer, format='PNG')
    return SimpleUploadedFile('poza.png', buffer.getvalue(), content_type='image/png')


class PozaProfilTests(MediaTestCase):
    def test_elev_incarca_o_imagine_valida(self):
        # Given
        elev = creeaza_elev('elev')
        self.client.force_login(elev)
        # When
        response = self.client.post(reverse('profil'), {'poza_profil': imagine_png()})
        # Then
        self.assertRedirects(response, reverse('profil'))
        self.assertTrue(ElevProfile.objects.get(user=elev).poza_profil.name.startswith('poze_profil/'))

    def test_html_deghizat_in_png_este_respins(self):
        # Given
        elev = creeaza_elev('elev')
        self.client.force_login(elev)
        fisier = SimpleUploadedFile('poza.png', b'<script>alert(1)</script>', content_type='image/png')
        # When
        response = self.client.post(reverse('profil'), {'poza_profil': fisier})
        # Then
        self.assertRedirects(response, reverse('profil'))
        self.assertFalse(ElevProfile.objects.get(user=elev).poza_profil)

    def test_svg_este_respins(self):
        # Given
        elev = creeaza_elev('elev')
        self.client.force_login(elev)
        fisier = SimpleUploadedFile('poza.svg', b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', content_type='image/svg+xml')
        # When
        self.client.post(reverse('profil'), {'poza_profil': fisier})
        # Then
        self.assertFalse(ElevProfile.objects.get(user=elev).poza_profil)

    def test_profesorul_nu_primeste_eroare_500(self):
        # Given
        self.client.force_login(creeaza_profesor('prof'))
        # When
        response = self.client.post(reverse('profil'), {'poza_profil': imagine_png()})
        # Then
        self.assertRedirects(response, reverse('profil'))


class RezumatSelectieTests(TestCase):
    def setUp(self):
        cache.clear()
        self.url = reverse('api_summarize_selection')
        self.body = json.dumps({'text': 'Un fragment de lectie suficient de lung pentru rezumat.'})

    def post(self):
        return self.client.post(self.url, self.body, content_type='application/json')

    def test_anonim_este_redirectionat_la_login(self):
        # When
        response = self.post()
        # Then
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse('login')))

    def test_get_nu_este_permis(self):
        # Given
        self.client.force_login(creeaza_elev('elev'))
        # When
        response = self.client.get(self.url)
        # Then
        self.assertEqual(response.status_code, 405)

    @mock.patch.dict(os.environ, {'MY_API_KEY': 'cheie-test'})
    @mock.patch('main.views.OpenAI')
    def test_eroarea_openai_nu_este_trimisa_clientului(self, openai):
        # Given
        openai.return_value.chat.completions.create.side_effect = RuntimeError('detaliu-intern-secret')
        self.client.force_login(creeaza_elev('elev'))
        # When
        with self.assertLogs('main.views', level='ERROR'):
            response = self.post()
        # Then
        self.assertEqual(response.status_code, 502)
        self.assertNotIn('detaliu-intern-secret', response.json()['error'])

    @mock.patch.dict(os.environ, {'MY_API_KEY': ''})
    def test_limita_de_cereri_per_utilizator(self):
        # Given
        self.client.force_login(creeaza_elev('elev'))
        with self.assertLogs('main.views', level='ERROR'):
            for _ in range(10):
                self.post()
        # When
        response = self.post()
        # Then
        self.assertEqual(response.status_code, 429)


class LectieAiTests(MediaTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        lectie = Lectie.objects.create(materie=Materie.objects.create(nume='Informatica'), an_studiu=9, titlu='Algoritmi')
        MaterialDidactic.objects.create(
            lectie=lectie, autor=creeaza_profesor('prof'), titlu='Curs',
            fisier=SimpleUploadedFile('curs.pdf', b'%PDF-1.4 test', content_type='application/pdf'),
        )
        self.url = reverse('lectie_ai', args=[lectie.pk])

    def test_anonim_este_redirectionat_la_login(self):
        # When
        response = self.client.get(self.url)
        # Then
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse('login')))

    def test_elev_din_alt_an_primeste_404(self):
        # Given
        self.client.force_login(creeaza_elev('elev10', an_studiu=10))
        # When
        response = self.client.get(self.url)
        # Then
        self.assertEqual(response.status_code, 404)

    @mock.patch('main.views._pipeline_ai', return_value=None)
    def test_fara_model_afiseaza_mesaj_in_loc_de_500(self, _pipeline):
        # Given
        self.client.force_login(creeaza_elev('elev9', an_studiu=9))
        # When
        response = self.client.get(self.url)
        # Then
        self.assertEqual(response.status_code, 200)
        self.assertIn('nu este disponibilă', response.context['error'])

    @mock.patch('main.views._extract_text_from_pdf_path', return_value='Text lectie.')
    @mock.patch('main.views._pipeline_ai')
    def test_rezultatul_este_pastrat_in_cache_per_material(self, pipeline, _extract):
        # Given
        pipeline.return_value.return_value = {'final_summary': 'Rezumat', 'quiz_results': [], 'original_lang': 'en'}
        self.client.force_login(creeaza_elev('elev9', an_studiu=9))
        # When
        self.client.get(self.url)
        response = self.client.get(self.url)
        # Then
        self.assertEqual(response.context['summary'], 'Rezumat')
        self.assertEqual(pipeline.return_value.call_count, 1)


class InregistrareTests(TestCase):
    def test_formularul_public_nu_expune_rolul(self):
        # Then
        self.assertNotIn('rol', CustomUserCreationForm().fields)

    def test_rolul_trimis_in_cerere_este_ignorat(self):
        # Given
        data = {
            'username': 'nou', 'first_name': 'Ion', 'last_name': 'Pop',
            'password1': 'Parola-Sigura-2025', 'password2': 'Parola-Sigura-2025',
            'rol': User.Rol.PROFESOR, 'an_studiu': 9, 'clasa_litera': 'A',
        }
        # When
        self.client.post(reverse('register'), data)
        # Then
        self.assertEqual(User.objects.get(username='nou').rol, User.Rol.ELEV)


class QuizPersonalitateTests(TestCase):
    def test_anonim_este_redirectionat_la_login(self):
        # When
        response = self.client.post(reverse('quiz'), {'q_1': 'x'})
        # Then
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse('login')))

    def test_profesorul_nu_primeste_eroare_500(self):
        # Given
        self.client.force_login(creeaza_profesor('prof'))
        # When
        response = self.client.post(reverse('quiz'), {'q_1': 'x'})
        # Then
        self.assertRedirects(response, reverse('profil'))

    def test_elevul_salveaza_codul(self):
        # Given
        elev = creeaza_elev('elev')
        self.client.force_login(elev)
        # When
        self.client.post(reverse('quiz'), {'q_1': 'a', 'q_2': 'b'})
        # Then
        self.assertEqual(ElevProfile.objects.get(user=elev).cod_quiz, 'a b')


class ImportEleviCommandTests(TestCase):
    def scrie_csv(self, continut):
        fisier = tempfile.NamedTemporaryFile('w', suffix='.csv', delete=False, encoding='utf-8')
        fisier.write(continut)
        fisier.close()
        self.addCleanup(os.unlink, fisier.name)
        return fisier.name

    def test_un_rand_invalid_anuleaza_importul_si_nu_raporteaza_conturi(self):
        # Given
        cale = self.scrie_csv('Nume,Prenume\nPopescu,Ion\nDoarNume\n')
        out = io.StringIO()
        # When
        with self.assertRaises(CommandError):
            call_command('import_elevi', '9', 'A', cale, stdout=out)
        # Then
        self.assertFalse(User.objects.filter(username='popescu.ion').exists())
        self.assertNotIn('Import finalizat', out.getvalue())

    def test_import_valid_creeaza_conturile(self):
        # Given
        cale = self.scrie_csv('Nume,Prenume\nPopescu,Ion\n')
        # When
        call_command('import_elevi', '9', 'A', cale, stdout=io.StringIO())
        # Then
        self.assertTrue(ElevProfile.objects.filter(user__username='popescu.ion', an_studiu=9).exists())
