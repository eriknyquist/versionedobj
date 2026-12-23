# Configuration file for the Sphinx documentation builder.
#
# This file only contains a selection of the most common options. For a full
# list see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html

# -- Path setup --------------------------------------------------------------

# If extensions (or modules to document with autodoc) are in another directory,
# add these directories to sys.path here. If the directory is relative to the
# documentation root, use os.path.abspath to make it absolute, like shown here.
#
import os
import sys
sys.path.insert(0, os.path.abspath('../..'))

from docutils import nodes
from sphinx.transforms.post_transforms import SphinxPostTransform
import sphinx_rtd_theme

# -- Project information -----------------------------------------------------

project = 'versionedobj'
copyright = '2022, Erik K. Nyquist'
author = 'Erik K. Nyquist'

version = 'v3.0.0'

# The full version, including alpha/beta/rc tags
release = version


# -- General configuration ---------------------------------------------------

# Add any Sphinx extension module names here, as strings. They can be
# extensions coming with Sphinx (named 'sphinx.ext.*') or your custom
# ones.
extensions = [
    'sphinx_rtd_theme',
    'sphinx.ext.autodoc',
    'sphinx.ext.viewcode',
    'sphinx.ext.githubpages'
]

# Add any paths that contain templates here, relative to this directory.
templates_path = ['_templates']

# List of patterns, relative to source directory, that match files and
# directories to ignore when looking for source files.
# This pattern also affects html_static_path and html_extra_path.
exclude_patterns = ['_build', 'Thumbs.db', '.DS_Store', 'tests', 'examples']


# -- Options for HTML output -------------------------------------------------

# The theme to use for HTML and HTML Help pages.  See the documentation for
# a list of builtin themes.
#
html_theme = 'sphinx_rtd_theme'

# Add any paths that contain custom static files (such as style sheets) here,
# relative to this directory. They are copied after the builtin static files,
# so a file named "default.css" will overwrite the builtin "default.css".
html_static_path = ['../../images/performance_graph.png']

def skip(app, what, name, obj, would_skip, options):
    if name == "__init__":
        return False
    return would_skip

class RemoveBadges(SphinxPostTransform):
    """
    Removes the badges in the README from the PDF docs, since they are SVG images, which cause
    errors in LaTeX. This must run before the transform that downloads images (priority 100).
    """
    default_priority = 50
    builders = ('latex',)

    def run(self, **kwargs):
        # Older versions of docutils only have 'traverse', and newer versions only have 'findall'
        find = getattr(self.document, 'findall', None) or self.document.traverse
        for node in list(find(nodes.image)):
            if '://' in node['uri'] and not node['uri'].endswith(('.png', '.jpg')):
                node.parent.remove(node)

def setup(app):
    app.add_post_transform(RemoveBadges)
    app.connect("autodoc-skip-member", skip)
