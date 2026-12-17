[1810.05286] Predictive Test Selection
Search
Submit
Donate
Press Enter to search · Advanced search
# Computer Science > Software Engineering
arXiv:1810.05286 (cs)
[Submitted on 11 Oct 2018 (v1), last revised 29 May 2019 (this version, v2)]
# Title:Predictive Test Selection
Authors:Mateusz Machalica, Alex Samylkin, Meredith Porth, Satish Chandra
View a PDF of the paper titled Predictive Test Selection, by Mateusz Machalica and 3 other authors
View PDF
HTML (experimental)
Abstract:Change-based testing is a key component of continuous integration at Facebook. However, a large number of tests coupled with a high rate of changes committed to our monolithic repository make it infeasible to run all potentially-impacted tests on each change. We propose a new predictive test selection strategy which selects a subset of tests to exercise for each change submitted to the continuous integration system. The strategy is learned from a large dataset of historical test outcomes using basic machine learning techniques. Deployed in production, the strategy reduces the total infrastructure cost of testing code changes by a factor of two, while guaranteeing that over 95% of individual test failures and over 99.9% of faulty changes are still reported back to developers. The method we present here also accounts for the non-determinism of test outcomes, also known as test flakiness.
Comments:
Camera-ready
Subjects:
Software Engineering (cs.SE)
Cite as:
arXiv:1810.05286 [cs.SE]
(or
arXiv:1810.05286v2 [cs.SE] for this version)
https://doi.org/10.48550/arXiv.1810.05286
Focus to learn more
arXiv-issued DOI via DataCite
## Submission history
From: Mateusz Machalica [view email]
[v1]
Thu, 11 Oct 2018 23:12:11 UTC (244 KB)
[v2]
Wed, 29 May 2019 21:33:41 UTC (244 KB)
Full-text links:
## Access Paper:
View a PDF of the paper titled Predictive Test Selection, by Mateusz Machalica and 3 other authors
View PDF
HTML (experimental)
TeX Source
view license
### Additional Features
Audio Summary
### Current browse context:
cs.SE
< prev
|
next >
new
|
recent
| 2018-10
Change to browse by:
cs
### References & Citations
SciX
Google Scholar
Semantic Scholar
### DBLP - CS Bibliography
listing | bibtex
Mateusz Machalica
Alex Samylkin
Meredith Porth
Satish Chandra
export BibTeX citation
Loading...
## BibTeX formatted citation
×
loading...
Data provided by:
### Bookmark
Bibliographic Tools
# Bibliographic and Citation Tools
Bibliographic Explorer Toggle
Bibliographic Explorer (What is the Explorer?)
Connected Papers Toggle
Connected Papers (What is Connected Papers?)
Litmaps Toggle
Litmaps (What is Litmaps?)
scite.ai Toggle
scite Smart Citations (What are Smart Citations?)
Code, Data, Media
# Code, Data and Media Associated with this Article
alphaXiv Toggle
alphaXiv (What is alphaXiv?)
Links to Code Toggle
CatalyzeX Code Finder for Papers (What is CatalyzeX?)
DagsHub Toggle
DagsHub (What is DagsHub?)
GotitPub Toggle
Gotit.pub (What is GotitPub?)
Huggingface Toggle
Hugging Face (What is Huggingface?)
ScienceCast Toggle
ScienceCast (What is ScienceCast?)
Demos
# Demos
Replicate Toggle
Replicate (What is Replicate?)
Spaces Toggle
Hugging Face Spaces (What is Spaces?)
Spaces Toggle
TXYZ.AI (What is TXYZ.AI?)
Related Papers
# Recommenders and Search Tools
Link to Influence Flower
Influence Flower (What are Influence Flowers?)
Core recommender toggle
CORE Recommender (What is CORE?)
Author
Venue
Institution
Topic
About arXivLabs
# arXivLabs: experimental projects with community collaborators
arXivLabs is a framework that allows collaborators to develop and share new arXiv features directly on our website.
Both individuals and organizations that work with arXivLabs have embraced and accepted our values of openness, community, excellence, and user data privacy. arXiv is committed to these values and only works with partners that adhere to them.
Have an idea for a project that will add value for arXiv's community? Learn more about arXivLabs.
Which authors of this paper are endorsers? |
Disable MathJax (What is MathJax?)
We gratefully acknowledge support from our major funders,
member institutions, ,
and all contributors.
About ·
Help ·
Contact ·
Copyright ·
Privacy ·
Accessibility ·
Operational Status (opens in new tab)
