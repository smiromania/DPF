import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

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
