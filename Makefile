.PHONY: verify run clean

verify:
	python3 verify.py

run:
	python3 run_scenario.py

clean:
	rm -rf artifacts
