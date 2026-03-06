#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
from fallbackimager.ewfimager import EWFImager

class EWFTest(EWFImager):

	def __init__(self):
		try:
			Path.home().joinpath(".config/fallbackimager/config.toml").unlink()
		except:
			pass
		super().__init__(
			["/dev/sda1"],
			"./",
			"Test01",
			"0001",
			"Stick01"
		)

		#imager.run()

		#print(imager.infos)