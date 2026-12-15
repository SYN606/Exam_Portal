from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import HttpRequest, HttpResponse, HttpResponsePermanentRedirect
from django.templatetags.static import static as static_url
from django.urls import include, path, reverse


def robots_txt_view(request: HttpRequest) -> HttpResponse:
    sitemap_url = f"{request.scheme}://{request.get_host()}{reverse('sitemap_xml')}"
    lines = [
        "User-agent: *",
        "Allow: /",
    ]
    if settings.ADMIN_URL == "admin/":
        lines.append("Disallow: /admin/")
    lines.extend([
        "Disallow: /dashboard/",
        "Disallow: /login/",
        "Disallow: /register/",
        "Disallow: /reset-password/",
        "Disallow: /exam/api/",
        "Disallow: /exam/result/",
        f"Sitemap: {sitemap_url}",
    ])
    return HttpResponse("\n".join(lines), content_type="text/plain")


def sitemap_xml_view(request: HttpRequest) -> HttpResponse:
    base = f"{request.scheme}://{request.get_host()}"
    public_urls = [
        reverse("home:homepage"),
        reverse("exam:exam_list"),
        reverse("home:about-us"),
        reverse("home:contact-us"),
        reverse("home:faq"),
    ]
    url_tags = "\n".join(
        f"  <url><loc>{base}{u}</loc><changefreq>weekly</changefreq></url>"
        for u in public_urls
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{url_tags}\n"
        "</urlset>\n"
    )
    return HttpResponse(xml, content_type="application/xml")


def favicon_view(request: HttpRequest) -> HttpResponse:
    return HttpResponsePermanentRedirect(static_url("img/favicon.svg"))


urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path("robots.txt", robots_txt_view, name="robots_txt"),
    path("sitemap.xml", sitemap_xml_view, name="sitemap_xml"),
    path("favicon.ico", favicon_view, name="favicon"),
    path("", include("home.urls")),
    path("exam/", include("exam.urls")),
]

handler400 = "home.views.custom_400_view"
handler404 = "home.views.custom_404_view"
handler500 = "home.views.custom_500_view"

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL,
                          document_root=settings.MEDIA_ROOT)
